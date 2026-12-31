import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import type { Shot, Project } from './types';
import { useGpuConfirm } from './gpuConfirm';
import { GpuStatusBar } from './GpuStatusBar';

type SlotTarget = { node_id: string; field: string } | null;
type ComfyTemplate = {
  id: string; name: string; model_family: string; source_format: string;
  slot_mapping: Record<string, SlotTarget>; cloud_risk_nodes: { node_id: string; class_type: string }[];
  node_count: number; is_preset: boolean; workflow_json: Record<string, { class_type: string; inputs: Record<string, unknown> }>;
};
type ComfyJob = {
  id: string; project_id: string; shot_id: string; prompt_id: string | null; status: string;
  compiled_prompt_text: string; error_message: string | null; created_at: string;
  result_files: { filename: string; local_path?: string; media_type: string; kind: string; download_url?: string; error?: string }[];
};
type StatusInfo = {
  online: boolean; base_url: string; message: string; registered_node_types?: number;
  source?: 'cinepilot_managed' | 'external' | 'offline';
  managed_pid?: number | null;
  gpus?: { name: string; vram_total_mb: number; vram_free_mb: number }[];
  queue?: { running: number; pending: number } | null;
};
type PreflightResult = {
  ok: boolean; summary: string; checked_node_count: number;
  missing_node_types: { node_id: string; class_type: string }[];
  invalid_combo_values: { node_id: string; class_type: string; field: string; value: string; is_model_file: boolean; sample_choices: string[]; choices_count: number }[];
  cloud_risk_nodes: { node_id: string; class_type: string }[];
};

const SLOT_LABELS: Record<string, string> = {
  prompt: '正向提示词', negative_prompt: '负向提示词（可选）', width: '宽度 (px)', height: '高度 (px)',
  length: '帧数 length', audio_frames: '音频帧数 frames_number（随帧数同步）', seed: '随机种子 seed', fps: '帧率 fps', input_image: '首帧图字段',
};

export function ComfyPanel({ api, project, shots, confirmFn, onNotice }: {
  api: ApiFn; project: Project | null; shots: Shot[];
  confirmFn: (msg: string) => boolean; onNotice: (msg: string) => void;
}) {
  const [baseUrl, setBaseUrl] = useState('http://127.0.0.1:8188');
  const [status, setStatus] = useState<StatusInfo | null>(null);
  const [templates, setTemplates] = useState<ComfyTemplate[]>([]);
  const [activeTpl, setActiveTpl] = useState<ComfyTemplate | null>(null);
  const [mappingDraft, setMappingDraft] = useState<Record<string, string>>({});
  const [selectedShotId, setSelectedShotId] = useState('');
  const [overrideWidth, setOverrideWidth] = useState('');
  const [overrideHeight, setOverrideHeight] = useState('');
  const [overrideLength, setOverrideLength] = useState('');
  const [overrideSeed, setOverrideSeed] = useState('');
  const [overridePrompt, setOverridePrompt] = useState('');
  const [jobs, setJobs] = useState<ComfyJob[]>([]);
  const [localDir, setLocalDir] = useState('D:/Comfy-Desktop/工作流');
  const [localFiles, setLocalFiles] = useState<{ file_name: string; full_path: string; size_kb: number }[]>([]);
  const [pasteMode, setPasteMode] = useState<'file' | 'json'>('file');
  const [jsonText, setJsonText] = useState('');
  const [importName, setImportName] = useState('');
  const [family, setFamily] = useState('auto');
  const [busyLocal, setBusyLocal] = useState(false);
  const [startingServer, setStartingServer] = useState(false);
  const [stoppingServer, setStoppingServer] = useState(false);
  const [installs, setInstalls] = useState<{ install_dir: string; custom_nodes_count: number; python_found: boolean }[]>([]);
  const [chosenInstallDir, setChosenInstallDir] = useState('');
  const [serverLogs, setServerLogs] = useState<string[]>([]);
  const [showServerLogs, setShowServerLogs] = useState(false);
  const [preflight, setPreflight] = useState<PreflightResult | null>(null);
  const [preflightBusy, setPreflightBusy] = useState(false);
  const [firstFramePath, setFirstFramePath] = useState('');
  const [uploadedImageRef, setUploadedImageRef] = useState('');
  const [uploadingImage, setUploadingImage] = useState(false);
  const [presets, setPresets] = useState<{ preset_key: string; name: string; model_family: string; note: string }[]>([]);

  useEffect(() => {
    api<{ items: typeof presets }>('/comfyui/presets').then(r => setPresets(r.items)).catch(() => setPresets([]));
  }, [api]);

  const installPreset = async (presetKey: string) => {
    setBusyLocal(true);
    try {
      const r = await api<{ template: ComfyTemplate }>(`/comfyui/presets/${presetKey}/install?comfyui_base_url=${encodeURIComponent(baseUrl)}`, { method: 'POST' });
      await refreshAll();
      openTemplate(r.template);
      onNotice(`已安装内置预设「${r.template.name}」，可直接点「运行前预检」检查后提交`);
    } catch (e) { onNotice('安装预设失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusyLocal(false); }
  };

  const latestBaseUrl = useRef(baseUrl);
  useEffect(() => {
    latestBaseUrl.current = baseUrl;
  }, [baseUrl]);

  const refreshAll = useCallback(async () => {
    const requestedUrl = baseUrl;
    try {
      const st = await api<StatusInfo>(`/comfyui/status?comfyui_base_url=${encodeURIComponent(requestedUrl)}`);
      if (latestBaseUrl.current === requestedUrl) setStatus(st);
    } catch (e) {
      if (latestBaseUrl.current === requestedUrl) {
        setStatus({ online: false, base_url: requestedUrl, message: e instanceof Error ? e.message : String(e) });
      }
    }
    try {
      const t = await api<{ items: ComfyTemplate[] }>('/comfyui/templates');
      setTemplates(t.items);
    } catch { /* handled via notice on user actions */ }
    try {
      const j = await api<{ items: ComfyJob[] }>('/comfyui/jobs' + (project ? `?project_id=${project.id}&` : '?') + `comfyui_base_url=${encodeURIComponent(requestedUrl)}`);
      if (latestBaseUrl.current === requestedUrl) setJobs(j.items);
    } catch { /* ignore */ }
  }, [api, baseUrl, project?.id]);

  useEffect(() => {
    void refreshAll();
    // Auto-poll job statuses while any job is queued/running
    const timer = setInterval(() => {
      void refreshAll();
    }, 4000);
    return () => clearInterval(timer);
  }, [refreshAll]);

  useEffect(() => {
    if (!selectedShotId && shots[0]) setSelectedShotId(shots[0].id);
  }, [shots, selectedShotId]);

  const loadInstalls = useCallback(async () => {
    try {
      const r = await api<{ installations: { install_dir: string; custom_nodes_count: number; python_found: boolean }[] }>('/comfyui/server/installations');
      setInstalls(r.installations.filter(i => i.python_found));
    } catch { /* ignore */ }
  }, [api]);

  useEffect(() => { void loadInstalls(); }, [loadInstalls]);

  const startBackgroundServer = async () => {
    setStartingServer(true);
    onNotice('正在后台无界面启动 ComfyUI，首次加载自定义节点可能需要 30~90 秒，请稍候…');
    try {
      const r = await api<{ message: string; online: boolean; managed?: boolean }>('/comfyui/server/start', {
        method: 'POST',
        body: JSON.stringify({ comfyui_base_url: baseUrl, install_dir: chosenInstallDir || null, timeout_s: 180 }),
      });
      onNotice(r.message);
      await refreshAll();
      if (r.managed) {
        const lg = await api<{ lines: string[] }>(`/comfyui/server/logs?comfyui_base_url=${encodeURIComponent(baseUrl)}`).catch(() => ({ lines: [] }));
        setServerLogs(lg.lines);
      }
    } catch (e) {
      onNotice('后台启动失败：' + (e instanceof Error ? e.message : String(e)));
    } finally { setStartingServer(false); }
  };

  const stopBackgroundServer = async () => {
    if (!confirmFn('确认停止由 CinePilot 在后台拉起的 ComfyUI 进程吗？（只会停止 CinePilot 自己启动的进程，绝不影响你自己打开的 ComfyUI）')) return;
    setStoppingServer(true);
    try {
      const r = await api<{ message: string }>('/comfyui/server/stop', {
        method: 'POST', body: JSON.stringify({ comfyui_base_url: baseUrl }),
      });
      onNotice(r.message);
      await refreshAll();
    } catch (e) { onNotice('停止失败：' + (e instanceof Error ? e.message : String(e))); } finally { setStoppingServer(false); }
  };

  const toggleLogs = async () => {
    const next = !showServerLogs;
    setShowServerLogs(next);
    if (next) {
      try {
        const lg = await api<{ lines: string[] }>(`/comfyui/server/logs?comfyui_base_url=${encodeURIComponent(baseUrl)}`);
        setServerLogs(lg.lines);
      } catch { setServerLogs([]); }
    }
  };

  const runPreflight = async () => {
    if (!activeTpl) { onNotice('请先选择一个工作流模板'); return; }
    setPreflightBusy(true);
    try {
      const r = await api<PreflightResult>('/comfyui/preflight', {
        method: 'POST',
        body: JSON.stringify({
          template_id: activeTpl.id, shot_id: selectedShotId || null,
          overrides: uploadedImageRef ? { input_image: uploadedImageRef } : {}, comfyui_base_url: baseUrl,
        }),
      });
      setPreflight(r);
      onNotice(r.summary);
    } catch (e) {
      setPreflight(null);
      onNotice('预检失败：' + (e instanceof Error ? e.message : String(e)));
    } finally { setPreflightBusy(false); }
  };

  const uploadFirstFrame = async () => {
    if (!firstFramePath.trim()) { onNotice('请输入首帧图片的本机完整路径（如 .png / .jpg）'); return; }
    setUploadingImage(true);
    try {
      const r = await api<{ image_ref: string }>('/comfyui/upload-image', {
        method: 'POST', body: JSON.stringify({ file_path: firstFramePath.trim(), comfyui_base_url: baseUrl }),
      });
      setUploadedImageRef(r.image_ref);
      onNotice(`首帧图已上传到 ComfyUI（${r.image_ref}），提交时会自动写入「首帧图字段」`);
    } catch (e) { onNotice('上传失败：' + (e instanceof Error ? e.message : String(e))); } finally { setUploadingImage(false); }
  };

  const openTemplate = (t: ComfyTemplate) => {
    setActiveTpl(t);
    setPreflight(null);
    setUploadedImageRef('');
    const draft: Record<string, string> = {};
    for (const [slot, target] of Object.entries(t.slot_mapping || {})) {
      draft[slot] = target ? `${target.node_id}::${target.field}` : '';
    }
    setMappingDraft(draft);
  };

  const saveMapping = async () => {
    if (!activeTpl) return;
    const sm: Record<string, SlotTarget> = {};
    for (const slot of Object.keys(SLOT_LABELS)) {
      const raw = mappingDraft[slot] || '';
      if (raw.includes('::')) {
        const [node_id, field] = raw.split('::');
        sm[slot] = { node_id, field };
      } else {
        sm[slot] = null;
      }
    }
    setBusyLocal(true);
    try {
      const updated = await api<ComfyTemplate>(`/comfyui/templates/${activeTpl.id}`, { method: 'PATCH', body: JSON.stringify({ slot_mapping: sm }) });
      setActiveTpl(updated);
      await refreshAll();
      onNotice('槽位映射已保存');
    } catch (e) { onNotice(e instanceof Error ? e.message : String(e)); } finally { setBusyLocal(false); }
  };

  const loadLocalDir = async () => {
    try {
      const r = await api<{ files: { file_name: string; full_path: string; size_kb: number }[] }>(`/comfyui/local-workflows?directory=${encodeURIComponent(localDir)}`);
      setLocalFiles(r.files);
      if (!r.files.length) onNotice('该目录下没有找到 .json 工作流文件');
    } catch (e) { onNotice(e instanceof Error ? e.message : String(e)); }
  };

  const importFile = async (filePath: string) => {
    setBusyLocal(true);
    try {
      const r = await api<{ template: ComfyTemplate }>('/comfyui/workflows/import-local-file', {
        method: 'POST', body: JSON.stringify({ file_path: filePath, model_family: family, name: importName || null, comfyui_base_url: baseUrl }),
      });
      await refreshAll();
      openTemplate(r.template);
      setImportName('');
      onNotice(`已导入工作流「${r.template.name}」（${r.template.node_count} 个节点），已自动识别槽位`);
    } catch (e) { onNotice(e instanceof Error ? e.message : String(e)); } finally { setBusyLocal(false); }
  };

  const importPastedJson = async () => {
    if (!jsonText.trim()) { onNotice('请先粘贴工作流 JSON 文本'); return; }
    setBusyLocal(true);
    try {
      const parsed = JSON.parse(jsonText);
      const fam = family === 'auto' ? 'custom' : family;
      const r = await api<{ template: ComfyTemplate }>('/comfyui/templates/import', {
        method: 'POST', body: JSON.stringify({ name: importName || '粘贴导入的工作流', model_family: fam, workflow: parsed, comfyui_base_url: baseUrl }),
      });
      await refreshAll(); openTemplate(r.template); setJsonText(''); setImportName('');
      onNotice(`工作流已导入（来源格式：${r.template.source_format === 'canvas' ? '画布 JSON，已自动转 API 格式' : 'API JSON'}）`);
    } catch (e) { onNotice('导入失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusyLocal(false); }
  };

  const buildOverrides = () => {
    const o: Record<string, unknown> = {};
    if (overrideWidth.trim()) o.width = Number(overrideWidth);
    if (overrideHeight.trim()) o.height = Number(overrideHeight);
    if (overrideLength.trim()) o.length = Number(overrideLength);
    if (overrideSeed.trim()) o.seed = Number(overrideSeed);
    if (uploadedImageRef && mappingDraft.input_image) o.input_image = uploadedImageRef;
    if (overridePrompt.trim()) o.prompt = overridePrompt.trim();
    return o;
  };

  const submitLocal = async (cloudRiskConfirmed = false) => {
    if (!activeTpl || !selectedShotId) { onNotice('请先选择工作流模板和目标镜头'); return; }
    const shot = shots.find(s => s.id === selectedShotId);
    const targetLabel = shot ? `「${shot.action.slice(0, 24)}」` : selectedShotId;
    let msg = `即将把镜头 ${targetLabel} 提交到本地 ComfyUI（${baseUrl}）执行，会占用本机 GPU 算力。\n`;
    if (preflight && !preflight.ok) {
      msg += `\n⚠️ 该工作流上次运行前预检未通过（${preflight.summary}），提交到 ComfyUI 大概率会失败！\n确认仍要尝试提交吗？`;
    }
    const hasCloudRisk = activeTpl.cloud_risk_nodes.length > 0;
    if (hasCloudRisk) {
      msg += `\n⚠️ 高危扣费警告：该工作流包含 ${activeTpl.cloud_risk_nodes.length} 个疑似云端计费节点（${activeTpl.cloud_risk_nodes.map(n => n.class_type).join('、')}），可能消耗云端 API 余额并产生真实扣费！\n确认你了解并自行承担这笔费用吗？`;
    } else {
      msg += '\n确认提交执行吗？';
    }
    if (!cloudRiskConfirmed) {
      const ok = isTestMode ? confirmFn(msg) : await gpuConfirm.askGpuConfirm(msg, !hasCloudRisk);
      if (!ok) return;
    }

    setBusyLocal(true);
    try {
      await api('/comfyui/jobs', {
        method: 'POST',
        body: JSON.stringify({
          template_id: activeTpl.id, shot_id: selectedShotId, overrides: buildOverrides(),
          confirm_local_gpu: true, confirm_cloud_risk: activeTpl.cloud_risk_nodes.length > 0, comfyui_base_url: baseUrl,
        }),
      });
      onNotice('任务已提交到本地 ComfyUI，正在后台跟踪进度');
      await refreshAll();
    } catch (e) { onNotice('提交失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusyLocal(false); }
  };

  const cancelJob = async (id: string) => {
    try {
      await api(`/comfyui/jobs/${id}/cancel?comfyui_base_url=${encodeURIComponent(baseUrl)}`, { method: 'POST' });
      onNotice('已发送取消指令'); await refreshAll();
    } catch (e) { onNotice(e instanceof Error ? e.message : String(e)); }
  };

  const currentShot = shots.find(s => s.id === selectedShotId);
  const notesTrim = (currentShot?.director_notes || '').trim();
  const defaultVisualPrompt = notesTrim.length >= 30 && /^[A-Za-z]/.test(notesTrim) ? notesTrim : (currentShot?.action || '');

  // Gather all widget inputs per node so user can map any field from dropdown
  const nodeFieldOptions: string[] = [];
  if (activeTpl) {
    for (const [nid, node] of Object.entries(activeTpl.workflow_json || {})) {
      for (const f of Object.keys(node.inputs || {})) {
        nodeFieldOptions.push(`${nid}::${f}`);
      }
    }
  }

  const gpuConfirm = useGpuConfirm('cinepilot_comfy_skip_gpu_confirm');
  const isTestMode = Boolean(import.meta.env?.MODE === 'test');

  return <div>
    {gpuConfirm.modal}
    <GpuStatusBar api={api} onNotice={onNotice} />
    <div className="panel" style={{ marginBottom: 14 }}>
      <div className="row space">
        <div>
          <h2 style={{ marginBottom: 6 }}>🎬 本地 ComfyUI 连接状态</h2>
          <div className="hint">默认地址 127.0.0.1:8188，仅连接本地/内网 ComfyUI。ComfyUI 未启动时不会影响其他页面使用。</div>
        </div>
        <div className="row">
          {status?.online && <span className="tag" style={{ background: status.source === 'cinepilot_managed' ? '#245a8a' : '#3b5e37' }}>
            {status.source === 'cinepilot_managed' ? `CinePilot 后台进程 (PID ${status.managed_pid})` : '外部已运行的 ComfyUI'}
          </span>}
          <span className="tag" style={{ background: status?.online ? '#1f6e4a' : '#6e3a3a' }}>{status?.online ? '● 在线' : '○ 离线'}</span>
        </div>
      </div>
      <div className="row" style={{ marginTop: 10 }}>
        <input style={{ maxWidth: 300 }} value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:8188" aria-label="ComfyUI 地址" />
        <button onClick={() => void refreshAll()}>刷新状态 / 健康检查</button>
        {!status?.online && <button className="primary" disabled={startingServer} onClick={() => void startBackgroundServer()}>{startingServer ? '后台启动中（最长 3 分钟）…' : '▶ 后台启动 ComfyUI（无窗口）'}</button>}
        {status?.online && status.source === 'cinepilot_managed' && <button disabled={stoppingServer} onClick={() => void stopBackgroundServer()}>{stoppingServer ? '停止中…' : '■ 停止后台 ComfyUI'}</button>}
        {status?.source === 'cinepilot_managed' && <button onClick={() => void toggleLogs()}>{showServerLogs ? '收起后台日志' : '查看后台日志'}</button>}
      </div>
      {!status?.online && installs.length > 0 && <div className="row" style={{ marginTop: 8 }}>
        <label className="hint">选择后台使用的安装目录：</label>
        <select aria-label="ComfyUI 安装目录" style={{ maxWidth: 420 }} value={chosenInstallDir} onChange={e => setChosenInstallDir(e.target.value)}>
          <option value="">自动选择最完整的安装（默认）</option>
          {installs.map(i => <option key={i.install_dir} value={i.install_dir}>{i.install_dir}（{i.custom_nodes_count} 个插件包）</option>)}
        </select>
      </div>}
      {status && !status.online && <p className="hint" style={{ color: '#e0a43a', marginTop: 8 }}>{status.message}</p>}
      {showServerLogs && <pre className="logBox">{serverLogs.join('\n') || '暂无后台日志'}</pre>}
    </div>

    <div className="grid two" style={{ marginBottom: 14 }}>
      <section className="panel">
        <h2>① 导入你的工作流（支持普通画布 JSON 和 API 格式）</h2>
        <div className="row">
          <button className={pasteMode === 'file' ? 'primary' : ''} onClick={() => setPasteMode('file')}>从本机文件路径导入</button>
          <button className={pasteMode === 'json' ? 'primary' : ''} onClick={() => setPasteMode('json')}>粘贴 JSON 文本</button>
        </div>
        <label className="field">模型系列预设（用于时长→帧数换算：H3 用 17k+5 @24fps，LTX 用 8n+1 @24fps）
          <select value={family} onChange={e => setFamily(e.target.value)}>
            <option value="auto">自动识别（按文件名/节点推断）</option>
            <option value="ltx25">LTX-2.5（本机 ComfyUI 推荐）</option>
            <option value="minimax_h3">MiniMax H3（ComfyUI）</option>
            <option value="ltx23">LTX-2.3</option>
            <option value="custom">通用自定义</option>
          </select>
        </label>
        <label className="field">导入后显示的模板名称（留空用文件名）<input value={importName} onChange={e => setImportName(e.target.value)} placeholder="例如：MiniMax H3 图生视频快版" /></label>

        {pasteMode === 'file' ? <>
          <label className="field">ComfyUI 工作流目录（用于一键浏览本机 .json 文件）
            <div className="row">
              <input value={localDir} onChange={e => setLocalDir(e.target.value)} placeholder="D:/Comfy-Desktop/工作流" />
              <button onClick={loadLocalDir}>列出目录文件</button>
            </div>
          </label>
          {localFiles.length > 0 && <div style={{ maxHeight: 200, overflow: 'auto', border: '1px solid var(--border-divider)', borderRadius: 8 }}>
            {localFiles.map(f => <div key={f.full_path} className="row space" style={{ padding: '6px 10px', borderBottom: '1px solid var(--border-divider)', fontSize: 12 }}>
              <span>{f.file_name} <small className="hint">({f.size_kb} KB)</small></span>
              <button disabled={busyLocal} onClick={() => void importFile(f.full_path)}>导入</button>
            </div>)}
          </div>}
          <label className="field">或直接输入完整 .json 路径<input placeholder="D:/Comfy-Desktop/工作流/video_minimax_h3_i2v_fast.json" id="manual-path" onChange={e => setImportName(importName)} /></label>
          <button className="primary" disabled={busyLocal} onClick={() => { const v = (document.getElementById('manual-path') as HTMLInputElement)?.value; if (v) void importFile(v); }}>导入指定文件</button>
        </> : <>
          <label className="field">粘贴 ComfyUI JSON（画布格式或 Save API Format 格式均可）<textarea value={jsonText} onChange={e => setJsonText(e.target.value)} placeholder='{"nodes": [...], "links": [...]}' /></label>
          <button className="primary" disabled={busyLocal} onClick={importPastedJson}>解析并导入 JSON</button>
        </>}
      </section>

      <section className="panel">
        <h2>② 已导入的工作流模板（{templates.length}）</h2>
        {presets.length > 0 && <div className="panel" style={{  }}>
          <div className="hint" style={{ marginBottom: 6 }}>内置本地预设模板（一键安装，无需手动找 JSON）：</div>
          <div className="row">
            {presets.map(p => <button key={p.preset_key} className="primary" disabled={busyLocal} title={p.note} onClick={() => void installPreset(p.preset_key)}>＋ {p.model_family === 'ltx25' ? 'LTX-2.5 本地文生视频' : p.name.slice(0, 18)}</button>)}
          </div>
        </div>}
        {templates.length === 0 ? <p className="hint">还没有模板。建议先从左侧直接导入你本机已调通的 MiniMax H3 或 LTX-2.3 工作流文件。</p> : <div style={{ maxHeight: 380, overflow: 'auto' }}>
          {templates.map(t => <div key={t.id} className="assetCard" style={{ marginBottom: 8, border: activeTpl?.id === t.id ? '1px solid #aa77ff' : undefined }}>
            <div className="row space">
              <strong style={{ cursor: 'pointer' }} onClick={() => openTemplate(t)}>{t.name}</strong>
              <span className="tag">{t.model_family}</span>
            </div>
            <div className="hint">{t.node_count} 节点 · 来源 {t.source_format === 'canvas' ? '画布（已转 API）' : 'API 格式'}</div>
            {t.cloud_risk_nodes.length > 0 && <div style={{ color: '#e05252', fontSize: 12, margin: '6px 0' }}>⚠️ 含 {t.cloud_risk_nodes.length} 个疑似云端计费节点（提交需二次确认）</div>}
            <div className="row" style={{ marginTop: 6 }}>
              <button onClick={() => openTemplate(t)}>编辑映射 / 去生成</button>
              <button onClick={async () => { try { await api(`/comfyui/templates/${t.id}`, { method: 'DELETE' }); if (activeTpl?.id === t.id) setActiveTpl(null); await refreshAll(); } catch (e) { onNotice(String(e)); } }}>删除模板</button>
            </div>
          </div>)}
        </div>}
      </section>
    </div>

    {activeTpl && <section className="panel" style={{ marginBottom: 14 }}>
      <div className="row space"><h2>③ 槽位映射与提交：{activeTpl.name}</h2><span className="hint">修改节点/字段后点「保存映射」</span></div>
      {activeTpl.cloud_risk_nodes.length > 0 && <div className="panel" style={{ borderColor: '#d94f4f', background: 'rgba(217, 79, 79, 0.12)', marginBottom: 12 }}>
        <strong style={{ color: '#e05252' }}>⚠️ 检测到疑似云端 API 计费节点</strong>
        <p style={{ color: '#9c2b2b', fontSize: 13, marginBottom: 0 }}>{activeTpl.cloud_risk_nodes.map(n => `节点 ${n.node_id}（${n.class_type}）`).join('；')}。提交时系统会要求你再次确认扣费风险，绝不静默执行。</p>
      </div>}

      <div className="grid two">
        {Object.entries(SLOT_LABELS).map(([slot, label]) => <label key={slot} className="field">{label}
          <select value={mappingDraft[slot] || ''} onChange={e => setMappingDraft(old => ({ ...old, [slot]: e.target.value }))}>
            <option value="">（不映射此槽位）</option>
            {Array.from(new Set([...(mappingDraft[slot] ? [mappingDraft[slot]] : []), ...nodeFieldOptions])).map(opt => {
              const [nid, fld] = opt.split('::');
              const ct = activeTpl.workflow_json[nid]?.class_type || '';
              const val = activeTpl.workflow_json[nid]?.inputs?.[fld];
              const preview = typeof val === 'string' ? val.slice(0, 24) : JSON.stringify(val);
              return <option key={opt} value={opt}>{label === '正向提示词' || label.startsWith('负向') ? `${nid}.${fld} (${ct}) → ${preview}` : `${opt} (${ct}) = ${preview}`}</option>;
            })}
          </select>
        </label>)}
      </div>
      <div className="row" style={{ marginTop: 6 }}>
        <button onClick={() => void saveMapping()} disabled={busyLocal}>▣ 保存映射设置</button>
        <button className="primary" disabled={preflightBusy || !status?.online} onClick={() => void runPreflight()}>{preflightBusy ? '预检中…' : '🔍 运行前预检（查节点与模型文件）'}</button>
      </div>
      {preflight && <div className="panel" style={{ marginTop: 10, borderColor: preflight.ok ? '#2e8b57' : '#d97706', background: preflight.ok ? 'rgba(46, 139, 87, 0.12)' : 'rgba(217, 119, 6, 0.12)' }}>
        <strong style={{ color: preflight.ok ? '#7ce8a8' : '#ffd08a' }}>{preflight.ok ? '✅ 预检通过' : '⚠️ 预检发现问题'}（检查 {preflight.checked_node_count} 个节点）</strong>
        <p style={{ fontSize: 13, margin: '6px 0' }}>{preflight.summary}</p>
        {preflight.missing_node_types.length > 0 && <ul style={{ fontSize: 12, margin: '4px 0', paddingLeft: 18 }}>
          {Array.from(new Set(preflight.missing_node_types.map(m => m.class_type))).map(ct => <li key={ct} style={{ color: '#d64545' }}>缺失节点类型：<code>{ct}</code>（需在 ComfyUI 安装对应插件包）</li>)}
        </ul>}
        {preflight.invalid_combo_values.length > 0 && <ul style={{ fontSize: 12, margin: '4px 0', paddingLeft: 18, maxHeight: 150, overflow: 'auto' }}>
          {preflight.invalid_combo_values.map(c => <li key={`${c.node_id}.${c.field}`} style={{ color: '#e0a43a' }}>节点 {c.node_id}（{c.class_type}）的 <code>{c.field}</code> 值「{c.value}」在本机找不到（当前可用 {c.choices_count} 项，例如：{c.sample_choices.slice(0, 2).join('、')}）</li>)}
        </ul>}
      </div>}
      {activeTpl.slot_mapping.input_image && <div className="panel" style={{ marginTop: 10, background: 'var(--bg-inset)' }}>
        <div className="hint">检测到工作流含首帧图字段（当前映射：{mappingDraft.input_image || '未指定'}）。<strong>默认优先使用「分镜编辑器 → 镜头参考图」里为目标镜头挂的「首帧」（没有则取第一张）并在提交时自动上传</strong>；若在这里手动上传了图片，则优先用你上传的这张：</div>
        <div className="row" style={{ marginTop: 6 }}>
          <input aria-label="首帧图片路径" style={{ flex: 1, minWidth: 220 }} placeholder="例如 D:/图片/first_frame.png" value={firstFramePath} onChange={e => setFirstFramePath(e.target.value)} />
          <button disabled={uploadingImage || !status?.online} onClick={() => void uploadFirstFrame()}>{uploadingImage ? '上传中…' : '上传到 ComfyUI'}</button>
        </div>
        {uploadedImageRef && <div className="hint" style={{ marginTop: 4, color: '#1f8a4c' }}>已就绪首帧：{uploadedImageRef}</div>}
      </div>}

      <hr style={{ borderColor: 'var(--border-divider)', margin: '18px 0' }} />
      <h2>④ 选择镜头并提交本地生成</h2>
      {!project || !shots.length ? <p className="hint">请先在上方项目中心打开一个含镜头的项目（当前可选镜头数：{shots.length}）。</p> : <>
        <label className="field">目标镜头<select value={selectedShotId} onChange={e => setSelectedShotId(e.target.value)}>{shots.map((s, i) => <option key={s.id} value={s.id}>S{String(i + 1).padStart(3, '0')}：{s.action.slice(0, 40)}（{s.duration_ms / 1000}s）</option>)}</select></label>
        <div className="panel insetBox"><span className="hint">将注入的正向提示词预览（优先使用镜头的英文视觉提示词，可在下方覆盖）：</span><p style={{ margin: '6px 0 0' }}>{defaultVisualPrompt}</p></div>
        <label className="field">提示词覆盖（可选，留空使用上方默认提示词）<textarea rows={2} value={overridePrompt} onChange={e => setOverridePrompt(e.target.value)} placeholder="留空则自动使用上方提示词" /></label>
        <div className="grid two" style={{ marginTop: 10 }}>
          <label className="field">覆盖宽度（留空按镜头/模板默认）<input type="number" value={overrideWidth} onChange={e => setOverrideWidth(e.target.value)} placeholder="如 1344 或 768" /></label>
          <label className="field">覆盖高度（留空自动按画幅）<input type="number" value={overrideHeight} onChange={e => setOverrideHeight(e.target.value)} placeholder="如 768 或 1344" /></label>
          <label className="field">覆盖帧数 length（留空按镜头时长与帧网格自动换算）<input type="number" value={overrideLength} onChange={e => setOverrideLength(e.target.value)} placeholder={activeTpl.model_family === 'minimax_h3' ? '17k+5，如 124' : '8n+1，如 121'} /></label>
          <label className="field">覆盖种子 seed（留空随机）<input type="number" value={overrideSeed} onChange={e => setOverrideSeed(e.target.value)} placeholder="随机" /></label>
        </div>
        <button className="primary" disabled={busyLocal || status?.online === false} onClick={() => void submitLocal()}>{activeTpl.cloud_risk_nodes.length ? '⚠️ 承担风险并提交（含云端节点）' : '▶ 提交到 ComfyUI 生成（本地）'}</button>
        {gpuConfirm.skipped && <span className="hint" style={{ marginLeft: 8 }}>已开启不再提醒（不含云端扣费节点）<button type="button" style={{ marginLeft: 6 }} onClick={gpuConfirm.restoreReminders}>恢复提醒</button></span>}
        {status?.online === false && <span className="hint" style={{ marginLeft: 10 }}>ComfyUI 离线时不可提交</span>}
      </>}
    </section>}

    <section className="panel">
      <div className="row space"><h2>本地生成记录（自动每 4 秒刷新状态）</h2><button onClick={() => void refreshAll()}>手动刷新</button></div>
      {jobs.length === 0 ? <p className="hint">暂无本地生成记录。</p> : jobs.map(j => <div key={j.id} className="assetCard" style={{ marginBottom: 10 }}>
        <div className="row space">
          <strong>{(() => {
            const idx = shots.findIndex(s => s.id === j.shot_id);
            return `${idx >= 0 ? 'S' + String(idx + 1).padStart(3, '0') : '镜头 ' + j.shot_id.slice(0, 6)} · ${idx >= 0 ? shots[idx].action.slice(0, 36) : j.compiled_prompt_text.slice(0, 50)}`;
          })()}</strong>
          <span className="tag">{{ succeeded: '已完成', failed: '失败', running: '运行中', queued: '排队中', cancelled: '已取消' }[j.status] || j.status}</span>
        </div>
        <div className="hint">任务 ID：{j.id.slice(0, 8)} · PromptID：{j.prompt_id?.slice(0, 8) || '未提交'} · 镜头 {j.shot_id.slice(0, 8)}</div>
        <details style={{ marginTop: 4 }}>
          <summary className="hint" style={{ cursor: 'pointer', fontSize: 12 }}>查看提交的完整提示词</summary>
          <pre className="output" style={{ maxHeight: 160, fontSize: 12, whiteSpace: 'pre-wrap' }}>{j.compiled_prompt_text}</pre>
        </details>
        {j.error_message && <div style={{ color: '#e05252', fontSize: 12, marginTop: 6 }}>{j.error_message}</div>}
        {['queued', 'running'].includes(j.status) && <div className="row" style={{ marginTop: 8 }}><button onClick={() => void cancelJob(j.id)}>取消任务</button></div>}
        {j.result_files.length > 0 && <div className="row" style={{ marginTop: 10, alignItems: 'flex-start' }}>
          {j.result_files.map((f, i) => <div key={i} style={{ maxWidth: 360 }}>
            {f.download_url && f.kind === 'video' && <video src={f.download_url} controls width="320" style={{ borderRadius: 8, background: '#000' }} />}
            {f.download_url && f.kind === 'image' && <img src={f.download_url} width="220" alt={f.filename} style={{ borderRadius: 8 }} />}
            <div className="hint" style={{ wordBreak: 'break-all' }}>{f.filename}{f.local_path ? <><br />保存路径：{f.local_path}</> : (f.error || '')}</div>
          </div>)}
        </div>}
      </div>)}
    </section>
  </div>;
}

