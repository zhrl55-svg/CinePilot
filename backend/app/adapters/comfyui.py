"""ComfyUI local connector: canvas-to-API converter, slot detection, and HTTP client.

Key rules:
- Only talks to the configured COMFYUI_BASE_URL (default http://127.0.0.1:8188).
- Supports BOTH ComfyUI API format ({node_id: {class_type, inputs}}) and Canvas format
  ({nodes: [...], links: [...]}) exported from the editor.
- Never submits a generation automatically: callers must explicitly invoke submit_prompt.
"""
from __future__ import annotations

from typing import Any

import httpx

# Cloud/billing API nodes (Comfy Partner nodes, official cloud wrappers) -> warn user explicitly.
CLOUD_NODE_KEYWORDS = (
    "comfycloud", "minimaxhailuo", "minimaxtexttovideo", "minimaximagetovideo", "minimaxi2v", "minimaxt2v",
    "ltxapi", "openai", "gemini", "veo", "sora", "klingapi", "runwayapi", "runwaygen", "pika", "luma",
    "ideogram", "recraft", "stability", "fluxapi", "bfl", "tripo", "hunyuan3dapi",
)

# Widget-like input types (non-link values that occupy slots in canvas widgets_values).
WIDGET_PRIMITIVES = {"INT", "FLOAT", "STRING", "BOOLEAN"}


def is_cloud_risk_node(class_type: str) -> bool:
    ct = class_type.lower()
    if "cloud" in ct or "api" in ct.replace("caption", ""):
        # exclude pure local nodes whose names merely contain those substrings? Be conservative: flag as risk.
        return True
    return any(k in ct for k in CLOUD_NODE_KEYWORDS)


def _is_widget_input(spec: Any) -> bool:
    """Per ComfyUI widget serialization rules, a spec like [[opt1, opt2]] or ['INT', ...] is a widget input."""
    if not isinstance(spec, list) or not spec:
        return False
    first = spec[0]
    if isinstance(first, list):  # COMBO options array
        return True
    if isinstance(first, str) and first in WIDGET_PRIMITIVES:
        return True
    return False


def detect_is_api_format(data: dict) -> bool:
    if not isinstance(data, dict):
        return False
    if "nodes" in data and isinstance(data["nodes"], list):
        return False
    # API format: keys are node id strings, values are dicts with class_type
    return any(isinstance(v, dict) and "class_type" in v for v in data.values())


def canvas_to_api(data: dict, object_info: dict | None = None) -> dict[str, dict]:
    """Convert ComfyUI canvas JSON to API-format workflow.

    Widget mapping rule: iterate node.inputs; for each input that is NOT linked AND corresponds to a
    widget parameter, take the next entry from widgets_values. For non-linked non-widget inputs
    (like optional socket inputs left unconnected), skip without consuming a widget value.
    """
    nodes = {n["id"]: n for n in data.get("nodes", []) if isinstance(n, dict) and "id" in n}
    links_by_id = {lk[0]: lk for lk in data.get("links", []) if isinstance(lk, list) and len(lk) >= 6}
    object_info = object_info or {}

    # Seed traversal from output/save nodes (nodes whose object_info declares output_node=True).
    # ComfyUI executes only the upstream graph of output nodes; orphan nodes and floating note nodes
    # are excluded. When object_info is unavailable, fall back to all non-muted nodes.
    def _is_output_node(n: dict) -> bool:
        if n.get("mode", 0) in (2, 4):
            return False
        return bool(object_info.get(n.get("type", ""), {}).get("output_node"))

    if object_info:
        seeds = [nid for nid, n in nodes.items() if _is_output_node(n)]
        if not seeds:
            seeds = [nid for nid, n in nodes.items() if n.get("mode", 0) not in (2, 4)]
    else:
        seeds = [nid for nid, n in nodes.items() if n.get("mode", 0) not in (2, 4)]

    # Resolve rgthree/krg SetNode -> GetNode implicit links for reachable check
    set_by_name = {}
    for n in nodes.values():
        if str(n.get("type", "")).lower().endswith("setnode") and n.get("mode", 0) not in (2, 4):
            for sv in (n.get("widgets_values") or []):
                if isinstance(sv, str):
                    set_by_name.setdefault(sv, n)
                    break

    active: set[Any] = set(seeds)
    queue: list[Any] = list(seeds)
    visited: set[Any] = set()
    while queue:
        cur = queue.pop(0)
        if cur in visited:
            continue
        visited.add(cur)
        n = nodes.get(cur)
        if not n:
            continue
        for inp in n.get("inputs") or []:
            if not isinstance(inp, dict):
                continue
            lid = inp.get("link")
            src_id = None
            if lid is not None and lid in links_by_id:
                src_id = links_by_id[lid][1]
            elif str(n.get("type", "")).lower().endswith("getnode"):
                # GetNode feeds via implicit name lookup from matching SetNode
                for wv in (n.get("widgets_values") or []):
                    if isinstance(wv, str) and wv in set_by_name:
                        src_id = set_by_name[wv]["id"]
                        break
            if src_id is None:
                continue
            src = nodes.get(src_id)
            if not src:
                continue
            if src.get("mode", 0) == 4:  # muted: drop
                continue
            if src.get("mode") == 2 and not str(src.get("type", "")).lower().endswith("setnode"):
                # Bypassed node: follow its first linked input directly for traversal connectivity
                for binp in src.get("inputs") or []:
                    blid = binp.get("link") if isinstance(binp, dict) else None
                    if blid in links_by_id:
                        bsrc = links_by_id[blid][1]
                        if bsrc not in visited:
                            queue.append(bsrc)
                            active.add(bsrc)
                continue
            queue.append(src_id)
            active.add(src_id)

    result: dict[str, dict] = {}
    for nid in sorted(active, key=lambda x: (str(type(x)), x)):
        n = nodes[nid]
        mode = n.get("mode", 0)
        if mode == 4:  # muted -> drop node
            continue
        if mode == 2:  # bypassed node: drop (pass-through links already rerouted below if simple passthrough)
            continue

        ct = n.get("type", "")
        spec = object_info.get(ct, {}).get("input", {})
        known_keys: list[str] = list(spec.get("required", {}).keys()) + list(spec.get("optional", {}).keys())

        inputs_dict: dict[str, Any] = {}
        widget_idx = 0
        wvals = n.get("widgets_values")
        if isinstance(wvals, dict):
            # Some nodes store widgets as name->value dict (modern Comfy serialization)
            for k, v in wvals.items():
                if k != "videopreview":
                    inputs_dict[k] = v
            widget_idx = -1  # consumed from dict

        # Map widgets_values using explicit inp['widget'] flags when present (ComfyUI modern format):
        # Any input entry with a 'widget' dict occupies one slot in widgets_values, EVEN IF linked via 'link'.
        ins_list = [i for i in (n.get("inputs") or []) if isinstance(i, dict)]
        has_explicit_widget_flag = any("widget" in i for i in ins_list)
        for inp in ins_list:
            name = inp.get("name")
            lid = inp.get("link")
            spec_item = (spec.get("required", {}) or {}).get(name) or (spec.get("optional", {}) or {}).get(name)
            is_widget_slot = bool(inp.get("widget")) if has_explicit_widget_flag else (_is_widget_input(spec_item) if spec_item else False)
            if is_widget_slot and widget_idx >= 0 and isinstance(wvals, list) and widget_idx < len(wvals):
                wval = wvals[widget_idx]
                widget_idx += 1
                # Linked widget inputs follow the link in API execution; keep link, and remember fallback
                # only if link is missing/unusable. Unlinked widget inputs use the widget value directly.
                if lid is not None and lid in links_by_id:
                    src_id = links_by_id[lid][1]
                    src_node = nodes.get(src_id)
                    if src_node and src_node.get("mode", 0) in (2, 4):
                        inputs_dict[name] = wval
                    else:
                        inputs_dict[name] = [str(src_id), int(links_by_id[lid][2])]
                else:
                    inputs_dict[name] = wval
                continue

            if lid is not None and lid in links_by_id:
                src_id = links_by_id[lid][1]
                src_node = nodes.get(src_id)
                if src_node and src_node.get("mode", 0) not in (2, 4):
                    inputs_dict[name] = [str(src_id), int(links_by_id[lid][2])]

        # Assign remaining widgets_values to unhandled object_info widget keys in declaration order.
        # This covers pure widgets NOT present in the node's `inputs` array (e.g. CLIPTextEncode.text
        # when never linked, or EmptyLTXVLatentVideo.batch_size after width/height/length linked widgets).
        if isinstance(wvals, list) and widget_idx >= 0 and widget_idx < len(wvals):
            ordered_keys = list(spec.get("required", {}).keys()) + list(spec.get("optional", {}).keys())
            for k in ordered_keys:
                if widget_idx >= len(wvals):
                    break
                if k in inputs_dict:
                    continue
                if _is_widget_input(spec.get("required", {}).get(k) or spec.get("optional", {}).get(k)):
                    inputs_dict[k] = wvals[widget_idx]
                    widget_idx += 1
            # Fallback for unknown custom nodes: attach leftover to unhandled named inputs
            if widget_idx < len(wvals):
                unhandled = [i.get("name") for i in ins_list if i.get("name") not in inputs_dict]
                for un, val in zip(unhandled, wvals[widget_idx:], strict=False):
                    inputs_dict[un] = val

        # For node types missing from object_info (custom nodes), fill remaining widgets_values sequentially into unhandled widget-looking names
        if not known_keys and isinstance(wvals, list) and widget_idx >= 0 and widget_idx < len(wvals):
            # Put leftover values into a generic field or known named slots from widgetConfig
            unhandled = [i.get("name") for i in (n.get("inputs") or []) if isinstance(i, dict) and i.get("name") not in inputs_dict]
            for un, val in zip(unhandled, wvals[widget_idx:], strict=False):
                inputs_dict[un] = val

        # Include prompt widgets that aren't listed in inputs array at all (common for pure widgets like filename_prefix)
        if isinstance(wvals, dict):
            pass

        result[str(nid)] = {"class_type": ct, "inputs": inputs_dict}
        if n.get("title"):
            result[str(nid)]["_meta"] = {"title": n["title"]}

    # Rewire links pointing to dropped bypassed nodes to their first connected upstream input
    def _resolve_bypass(src_id: str, visited_bp: set[Any]) -> tuple[str, int] | None:
        if src_id in visited_bp:
            return None
        visited_bp.add(src_id)
        n = nodes.get(src_id)
        if not n:
            return None
        for binp in n.get("inputs") or []:
            if not isinstance(binp, dict) or not binp.get("widget"):
                blid = binp.get("link") if isinstance(binp, dict) else None
                if blid in links_by_id:
                    bsrc = str(links_by_id[blid][1])
                    bslot = int(links_by_id[blid][2])
                    if bsrc in nodes and nodes[bsrc].get("mode") == 2:
                        return _resolve_bypass(bsrc, visited_bp)
                    return bsrc, bslot
        return None

    for node in result.values():
        ins = node["inputs"]
        for fname, val in list(ins.items()):
            if isinstance(val, list) and len(val) == 2 and val[0] not in result:
                resolved = _resolve_bypass(str(val[0]), set()) if nodes.get(val[0], {}).get("mode") == 2 else None
                if resolved and str(resolved[0]) in result:
                    ins[fname] = [str(resolved[0]), resolved[1]]
                else:
                    ins.pop(fname, None)

    return result


def normalize_workflow(data: dict, object_info: dict | None = None) -> tuple[dict[str, dict], str]:
    if detect_is_api_format(data):
        out = {}
        for k, v in data.items():
            if isinstance(v, dict) and "class_type" in v:
                node_copy = {"class_type": v["class_type"], "inputs": dict(v.get("inputs") or {})}
                if v.get("_meta"):
                    node_copy["_meta"] = v["_meta"]
                out[str(k)] = node_copy
        return out, "api"
    if "nodes" in data and isinstance(data["nodes"], list):
        return canvas_to_api(data, object_info), "canvas"
    raise ValueError("无法识别的工作流格式：既不是 ComfyUI API 格式（含 class_type），也不是画布格式（含 nodes/links）")


def detect_cloud_risk(workflow: dict[str, dict]) -> list[dict]:
    risks = []
    for nid, node in workflow.items():
        ct = str(node.get("class_type", ""))
        if is_cloud_risk_node(ct):
            risks.append({"node_id": str(nid), "class_type": ct})
    return risks


def _is_text_socket(val: Any) -> bool:
    return isinstance(val, str)


def detect_slots(workflow: dict[str, dict]) -> dict[str, list[dict]]:
    """Return candidate {node_id, field, current_value, label} lists for each slot."""
    slots: dict[str, list[dict]] = {k: [] for k in ["prompt", "negative_prompt", "width", "height", "length", "audio_frames", "seed", "fps", "input_image"]}
    text_candidates: list[tuple[int, dict]] = []

    SKIP_TEXT_FIELDS = {
        "filename_prefix", "format", "pix_fmt", "sampler_name", "scheduler", "task_type", "audio_mode",
        "unet_name", "vae_name", "ckpt_name", "clip_name", "lora_name", "model_name", "file_path", "image",
        "audio", "seed_mode", "prefix", "suffix", "separator", "delimiter",
    }
    for nid, node in workflow.items():
        ct = str(node.get("class_type", "")).lower()
        ins = node.get("inputs") or {}
        for field, val in ins.items():
            fl = field.lower()
            if isinstance(val, str):
                if fl == "image" and "loadimage" in ct:
                    slots["input_image"].append({"node_id": str(nid), "field": field, "current_value": val, "label": f"{nid}.{ct}.image={val}"})
                if fl in SKIP_TEXT_FIELDS:
                    continue
                # For CLIPTextEncode with unlinked text in inputs
                score = 0
                label = f"节点 {nid}（{node.get('class_type')}）.{field}"
                if fl in ("prompt", "text"):
                    score += 50
                if fl == "text" and "cliptextencode" in ct.replace("_", ""):
                    score += 40
                if "prompt" in ct and "enhancer" not in ct and "negative" not in ct:
                    score += 20
                title = str(node.get("_meta", {}).get("title", "")).lower()
                if "positive" in title or "正面" in title:
                    score += 40
                if "negative" in title or "负面" in title:
                    score = -100  # mark as negative candidate below
                if any(k in ct for k in ("save", "combine", "loader")):
                    continue
                text_candidates.append((score, {"node_id": str(nid), "field": field, "current_value": val[:120], "label": label, "_neg_hint": score < 0}))
            if fl in ("width",) and (isinstance(val, int) or isinstance(val, list)):
                cv = val if isinstance(val, int) else f"←连线 {val}"
                slots["width"].append({"node_id": str(nid), "field": field, "current_value": val if isinstance(val, int) else 1344, "label": f"{nid}.{ct}.width（当前 {cv}）"})
            if fl in ("height",) and (isinstance(val, int) or isinstance(val, list)):
                cv = val if isinstance(val, int) else f"←连线 {val}"
                slots["height"].append({"node_id": str(nid), "field": field, "current_value": val if isinstance(val, int) else 768, "label": f"{nid}.{ct}.height（当前 {cv}）"})
            if fl in ("length", "frames", "num_frames", "frame_count") and (isinstance(val, int) or isinstance(val, list)):
                cv = val if isinstance(val, int) else f"←连线 {val}"
                slots["length"].append({"node_id": str(nid), "field": field, "current_value": val if isinstance(val, int) else 124, "label": f"{nid}.{ct}.{field}（当前 {cv}）"})
            if fl == "frames_number" and (isinstance(val, int) or isinstance(val, list)):
                slots["audio_frames"].append({"node_id": str(nid), "field": field, "current_value": val if isinstance(val, int) else 97})
            if fl in ("seed", "noise_seed") and isinstance(val, int):
                slots["seed"].append({"node_id": str(nid), "field": field, "current_value": val, "label": f"{nid}.{ct}.{field}"})
            if fl in ("fps", "frame_rate") and isinstance(val, (int, float)):
                slots["fps"].append({"node_id": str(nid), "field": field, "current_value": val, "label": f"{nid}.{ct}.{field}={val}"})
            if fl == "image" and isinstance(val, str) and "loadimage" in ct:
                slots["input_image"].append({"node_id": str(nid), "field": field, "current_value": val, "label": f"{nid}.{ct}.image={val}"})

    text_candidates.sort(key=lambda x: -x[0])
    for score, cand in text_candidates:
        if score < 0 or cand.get("_neg_hint"):
            slots["negative_prompt"].append(cand)
        else:
            slots["prompt"].append(cand)
    # de-dup
    for k in slots:
        seen = set()
        uniq = []
        for item in slots[k]:
            ident = (item["node_id"], item["field"])
            if ident not in seen:
                seen.add(ident)
                uniq.append(item)
        slots[k] = uniq
    return slots


def auto_mapping(slots: dict[str, list[dict]]) -> dict[str, dict | None]:
    mapping: dict[str, dict | None] = {}
    for slot in ("prompt", "negative_prompt", "width", "height", "length", "audio_frames", "seed", "fps", "input_image"):
        cand = slots.get(slot) or []
        if not cand:
            mapping[slot] = None
        else:
            mapping[slot] = {"node_id": cand[0]["node_id"], "field": cand[0]["field"]}
    return mapping


def apply_slot_values(workflow: dict[str, dict], mapping: dict[str, dict | None], values: dict[str, Any], override_links: bool = True) -> dict[str, dict]:
    """Fill mapped slots in workflow. When override_links is True, writing a scalar value disconnects
    any upstream [node_id, slot] link on that input so the explicit value takes effect."""
    import copy
    wf = copy.deepcopy(workflow)
    for slot_name, target in (mapping or {}).items():
        if not target:
            continue
        if slot_name not in values or values[slot_name] is None:
            continue
        nid = str(target.get("node_id", ""))
        field = target.get("field", "")
        if nid not in wf:
            raise ValueError(f"映射的节点 {nid} 在导入的工作流中不存在（槽位 {slot_name}）")
        ins = wf[nid].setdefault("inputs", {})
        val = values[slot_name]
        if override_links or not (isinstance(ins.get(field), list)):
            ins[field] = val
    # Clean up internal metadata keys ComfyUI ignores/complains about only _meta is allowed
    for node in wf.values():
        node.pop("_meta", None)
    return wf


class ComfyUIClient:
    """Thin httpx client for local ComfyUI HTTP endpoints."""

    def __init__(self, base_url: str, timeout_s: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def system_stats(self) -> dict:
        r = httpx.get(f"{self.base_url}/system_stats", timeout=self.timeout_s)
        r.raise_for_status()
        return r.json()

    def object_info(self) -> dict:
        r = httpx.get(f"{self.base_url}/object_info", timeout=max(self.timeout_s, 30.0))
        r.raise_for_status()
        return r.json()

    def queue(self) -> dict:
        r = httpx.get(f"{self.base_url}/queue", timeout=self.timeout_s)
        r.raise_for_status()
        return r.json()

    def submit_prompt(self, workflow: dict[str, dict], client_id: str) -> dict:
        r = httpx.post(f"{self.base_url}/prompt", json={"prompt": workflow, "client_id": client_id}, timeout=self.timeout_s)
        if r.status_code >= 400:
            raise RuntimeError(f"ComfyUI 拒绝了工作流（HTTP {r.status_code}）：{r.text[:400]}")
        return r.json()

    def history(self, prompt_id: str) -> dict:
        r = httpx.get(f"{self.base_url}/history/{prompt_id}", timeout=self.timeout_s)
        r.raise_for_status()
        return r.json()

    def interrupt(self) -> dict:
        r = httpx.post(f"{self.base_url}/interrupt", timeout=self.timeout_s)
        r.raise_for_status()
        return r.json()

    def delete_queue(self, prompt_id: str) -> None:
        r = httpx.post(f"{self.base_url}/queue", json={"delete": [prompt_id]}, timeout=self.timeout_s)
        r.raise_for_status()

    def download_view(self, filename: str, subfolder: str = "", folder_type: str = "output") -> bytes:
        r = httpx.get(f"{self.base_url}/view", params={"filename": filename, "subfolder": subfolder, "type": folder_type}, timeout=max(self.timeout_s * 6, 60.0))
        r.raise_for_status()
        return r.content

    def upload_image(self, file_bytes: bytes, filename: str, subfolder: str = "cinepilot", overwrite: bool = True) -> dict:
        r = httpx.post(
            f"{self.base_url}/upload/image",
            files={"image": (filename, file_bytes)},
            data={"subfolder": subfolder, "overwrite": "true" if overwrite else "false"},
            timeout=max(self.timeout_s * 3, 60.0),
        )
        r.raise_for_status()
        return r.json()
