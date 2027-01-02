"""Stable human-readable identifiers stored with project visual assets."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Character, Scene

_CODE_RE = re.compile(r"\b(CHAR|SCENE)-(\d{3,})\b", re.IGNORECASE)


def _code_from(data: dict, prefix: str) -> str:
    saved = str(data.get("asset_code") or "").strip().upper()
    if saved.startswith(f"{prefix}-") and saved[len(prefix) + 1 :].isdigit():
        return saved
    match = _CODE_RE.search(str(data.get("image_prompt_en") or ""))
    if match and match.group(1).upper() == prefix:
        return f"{prefix}-{int(match.group(2)):03d}"
    return ""


def _prompt_with_identity(prompt: str, prefix: str, code: str, name: str) -> str:
    label = "Character" if prefix == "CHAR" else "Scene"
    prompt = (prompt or "").strip()
    prompt = re.sub(rf"(?im)^{label} ID\s*:\s*.*(?:\n|$)", "", prompt)
    prompt = re.sub(rf"(?im)^{label} Name\s*:\s*.*(?:\n|$)", "", prompt)
    heading = f"{label} ID: {code}\n{label} Name: {name.strip()}"
    return f"{heading}\n\n{prompt}" if prompt else heading


def ensure_project_asset_codes(db: Session, project_id: str, asset_type: str) -> list:
    if asset_type == "character":
        model, prefix, field = Character, "CHAR", "appearance"
        order_column = Character.created_at
    elif asset_type == "scene":
        model, prefix, field = Scene, "SCENE", "environment"
        order_column = Scene.created_at
    else:
        raise ValueError(f"Unsupported visual asset type: {asset_type}")

    items = list(db.scalars(select(model).where(model.project_id == project_id).order_by(order_column, model.id)).all())
    used: set[str] = set()
    changed = False
    for item in items:
        original = dict(getattr(item, field) or {})
        data = dict(original)
        code = _code_from(data, prefix)
        if code:
            data["asset_code"] = code
            used.add(code)
            prompt = str(data.get("image_prompt_en") or "")
            if prompt:
                data["image_prompt_en"] = _prompt_with_identity(prompt, prefix, code, item.name)
            if data != original:
                setattr(item, field, data)
                changed = True

    sequence = max((int(code.split("-")[-1]) for code in used), default=0) + 1
    for item in items:
        data = dict(getattr(item, field) or {})
        if data.get("asset_code"):
            continue
        while f"{prefix}-{sequence:03d}" in used:
            sequence += 1
        code = f"{prefix}-{sequence:03d}"
        sequence += 1
        used.add(code)
        data["asset_code"] = code
        prompt = str(data.get("image_prompt_en") or "")
        if prompt:
            data["image_prompt_en"] = _prompt_with_identity(prompt, prefix, code, item.name)
        setattr(item, field, data)
        changed = True
    if changed:
        db.commit()
    return items


def next_asset_code(items: list, prefix: str, field: str) -> str:
    highest = 0
    for item in items:
        data = getattr(item, field, None) or {}
        code = _code_from(dict(data), prefix)
        if code:
            highest = max(highest, int(code.split("-")[-1]))
    return f"{prefix}-{highest + 1:03d}"


def add_asset_identity(data: dict, prefix: str, code: str, name: str) -> dict:
    result = dict(data or {})
    result["asset_code"] = code
    if str(result.get("image_prompt_en") or "").strip():
        result["image_prompt_en"] = _prompt_with_identity(result["image_prompt_en"], prefix, code, name)
    return result
