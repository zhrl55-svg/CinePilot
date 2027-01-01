import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import type { Shot, Project } from './types';
import { useGpuConfirm } from './gpuConfirm';
import { GpuStatusBar } from './GpuStatusBar';
import { PromptEditorBox } from './PromptEditorBox';
import { useShotGenerationQueue } from './useShotGenerationQueue';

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

const OUTPUT_CT = new Set(['SaveVideo', 'SaveImage', 'VHS_VideoCombine', 'SaveWEBM', 'SaveAnimatedPNG', 'SaveAnimatedWEBP', 'PreviewImage', 'DecodeAndSaveVideo']);
function moveBatchOrder(ids: string[], id: string, delta: number): string[] {
  const from = ids.indexOf(id), to = from + delta;
  if (from < 0 || to < 0 || to >= ids.length) return ids;
  const next = [...ids]; [next[from], next[to]] = [next[to], next[from]]; return next;
}
function templateHasOutput(t: ComfyTemplate): boolean {
  return Object.values(t.workflow_json || {}).some(n => OUTPUT_CT.has(String(n.class_type || '')));
}
function friendlyJobError(msg: string): string {
  if (msg.includes('prompt_no_outputs') || msg.includes('Prompt has no outputs')) {
    return '旧骨架模板缺少输出保存节点（SaveVideo），该模板已在提交时自动补齐，请重新提交（此条为修复前生成的旧记录）。';
  }
  return msg;
}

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
  const [showMapping, setShowMapping] = useState(false);
  const [mappingDraft, setMappingDraft] = useState<Record<string, string>>({});
  const [selectedShotId, setSelectedShotId] = useState('');
  const [batchShotIds, setBatchShotIds] = useState<string[]>([]);
  const [overrideSize, setOverrideSize] = useState(() => localStorage.getItem('cinepilot_comfy_size') || '');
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
  const [firstFramePath, setFirstFramePath] = useState('');
  const [uploadedImageRef, setUploadedImageRef] = useState('');
  const [uploadingImage, setUploadingImage] = useState(false);
  const [presets, setPresets] = useState<{ preset_key: string; name: string; model_family: string; note: string }[]>([]);

  useEffect(() => {
    api<{ settings: { comfyui_base_url?: string; comfyui_install_dir?: string; comfyui_workflows_dir?: string } }>('/settings/local-engines')
      .then(r => {
        if (r.settings.comfyui_base_url) setBaseUrl(r.settings.comfyui_base_url);
        if (r.settings.comfyui_install_dir) setChosenInstallDir(r.settings.comfyui_install_dir);
        if (r.settings.comfyui_workflows_dir) setLocalDir(r.settings.comfyui_workflows_dir);
      }).catch(() => { /* keep local defaults */ });
  }, [api]);

  useEffect(() => {
    api<{ items: typeof presets }>('/comfyui/presets').then(r => setPresets(r.items)).catch(() => setPresets([]));
  }, [api]);

  const installPreset = async (presetKey: string) => {
    setBusyLocal(true);
    try {
      const r = await api<{ template: ComfyTemplate }>(`/comfyui/presets/${presetKey}/install?comfyui_base_url=${encodeURIComponent(baseUrl)}`, { method: 'POST' });
      await refreshAll();
      openTemplate(r.template);
      onNotice(`已安装内置预设「${r.template.name}」，已自动完成槽位映射，可直接选择镜头提交`);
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

  useEffect(() => {
    if (!activeTpl) { setMappingDraft({}); return; }
    const draft: Record<string, string> = {};
    for (const [slot, target] of Object.entries(activeTpl.slot_mapping || {})) {
      draft[slot] = target ? `${target.node_id}::${target.field}` : '';
    }
    setMappingDraft(draft);
    setShowMapping(false);
  }, [activeTpl?.id]);

  // Restore project's chosen workflow template once templates are loaded or project changes
  const restoredProjRef = useRef<string | null>(null);
  useEffect(() => {
    if (!templates.length) return;
    const projKey = project?.id || '__global__';
    const signature = `${projKey}:${templates.map(t => t.id).join(',')}`;
    if (restoredProjRef.current === signature) return;
    restoredProjRef.current = signature;
    try {
      const savedId = localStorage.getItem('cinepilot_comfy_tpl:' + projKey);
      if (savedId) {
        const found = templates.find(t => t.id === savedId);
        if (found && found.id !== activeTpl?.id) {
          setActiveTpl(found);
          return;
        }
      }
      if (activeTpl && !templates.some(t => t.id === activeTpl.id)) {
        // Currently selected template was deleted
        setActiveTpl(null);
      }
    } catch { /* ignore */ }
  }, [templates, project?.id, activeTpl?.id]);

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
    try { localStorage.setItem('cinepilot_comfy_tpl:' + (project?.id || '__global__'), t.id); localStorage.setItem('cinepilot_comfy_tpl:__global__', t.id); } catch { /* ignore */ }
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

  const effectiveMapping: Record<string, string> = (() => {
    const m: Record<string, string> = {};
    for (const [k, v] of Object.entries(activeTpl?.slot_mapping || {})) m[k] = v ? (v.node_id + '::' + v.field) : '';
    return m;
  })();

  const buildOverrides = () => {
    const o: Record<string, unknown> = {};
    if (overrideSize.trim() && overrideSize.includes('x')) {
      const [w, h] = overrideSize.split('x').map(Number);
      if (w > 0 && h > 0) { o.width = w; o.height = h; }
    }
    if (overrideLength.trim()) o.length = Number(overrideLength);
    if (overrideSeed.trim()) o.seed = Number(overrideSeed);
    if (uploadedImageRef && (effectiveMapping.input_image || mappingDraft.input_image)) o.input_image = uploadedImageRef;
    if (overridePrompt.trim()) o.prompt = overridePrompt.trim();
    return o;
  };

  const shotQueue = useShotGenerationQueue({
    api, engine: 'comfyui', projectId: project?.id || '__no_project__', serviceUrl: baseUrl, onNotice,
    submit: async shotId => {
      if (!activeTpl) throw new Error('请先选择 ComfyUI 工作流模板');
      const overrides = buildOverrides();
      delete overrides.prompt;
      delete overrides.input_image;
      const job = await api<{ id: string }>('/comfyui/jobs', { method: 'POST', body: JSON.stringify({ template_id: activeTpl.id, shot_id: shotId, overrides, confirm_local_gpu: true, confirm_cloud_risk: false, comfyui_base_url: baseUrl }) });
      await refreshAll();
      return job;
    },
  });

  const submitLocal = async (cloudRiskConfirmed = false) => {
    if (!activeTpl || !selectedShotId) { onNotice('请先选择工作流模板和目标镜头'); return; }
    const shot = shots.find(s => s.id === selectedShotId);
    const targetLabel = shot ? `「${shot.action.slice(0, 24)}」` : selectedShotId;
    let msg = `即将把镜头 ${targetLabel} 提交到本地 ComfyUI（${baseUrl}）执行，会占用本机 GPU 算力。\n`;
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

  const submitBatch = async () => {
    if (!activeTpl || !batchShotIds.length) return;
    if (shotQueue.queue.entries.some(item => item.status === 'pending' || item.status === 'running')) { onNotice('当前队列尚未结束，请先继续、暂停或取消剩余任务'); return; }
    if (activeTpl.cloud_risk_nodes.length) { onNotice('批量队列仅支持无云端风险的本地工作流；请先选择纯本地模板。'); return; }
    if (!confirmFn(`将按分镜顺序把 ${batchShotIds.length} 个镜头加入本地 ComfyUI 任务队列，沿用当前模板和参数。继续？`)) return;
    shotQueue.start(batchShotIds);
    setBatchShotIds([]);
  };

  const cancelJob = async (id: string) => {
    try {
      await api(`/comfyui/jobs/${id}/cancel?comfyui_base_url=${encodeURIComponent(baseUrl)}`, { method: 'POST' });
      onNotice('已发送取消指令'); await refreshAll();
    } catch (e) { onNotice(e instanceof Error ? e.message : String(e)); }
  };

  const currentShot = shots.find(s => s.id === selectedShotId);
  const notesTrim = (currentShot?.director_notes || '').trim();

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
      <section className="panel stepSection step-purple">
        <h2 className="stepHead"><span className="stepBadge">①</span>导入你的工作流（支持普通画布 JSON 和 API 格式）</h2>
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

      <section className="panel stepSection step-blue">
        <h2 className="stepHead"><span className="stepBadge">②</span>已导入的工作流模板（{templates.length}）</h2>
        {presets.length > 0 && <div className="panel" style={{  }}>
          <div className="hint" style={{ marginBottom: 6 }}>内置本地预设模板（一键安装，无需手动找 JSON）：</div>
          <div className="row">
            {presets.map(p => <button key={p.preset_key} className="primary" disabled={busyLocal} title={p.note} onClick={() => void installPreset(p.preset_key)}>＋ {p.model_family === 'ltx25' ? 'LTX-2.5 本地文生视频' : p.name.slice(0, 18)}</button>)}
          </div>
        </div>}
        {templates.length === 0 ? <p className="hint">还没有模板。建议先从左侧直接导入你本机已调通的 MiniMax H3 或 LTX-2.3 工作流文件。</p> : <div style={{ maxHeight: 380, overflow: 'auto' }}>
          {templates.map(t => <div key={t.id} className="assetCard" style={{ marginBottom: 8, border: activeTpl?.id === t.id ? '2px solid #38a8ff' : undefined, background: activeTpl?.id === t.id ? 'rgba(56, 168, 255, 0.10)' : undefined }}>
            <div className="row space">
              <strong style={{ cursor: 'pointer' }} onClick={() => openTemplate(t)}>{t.name}</strong>
              <span className="tag">{t.model_family}</span>
            </div>
            <div className="hint">{t.node_count} 节点 · 来源 {t.source_format === 'canvas' ? '画布（已转 API）' : 'API 格式'}</div>
            {!templateHasOutput(t) && <div style={{ color: '#f59e0b', fontSize: 12, marginTop: 4 }}>⚠️ 这是旧版无输出节点的骨架模板（提交时会自动补齐；也可点下方按钮永久补全）</div>}
            {t.cloud_risk_nodes.length > 0 && <div style={{ color: '#e05252', fontSize: 12, margin: '6px 0' }}>⚠️ 含 {t.cloud_risk_nodes.length} 个疑似云端计费节点（提交需二次确认）</div>}
            <div className="row" style={{ marginTop: 6, flexWrap: 'wrap' }}>
              <button className={activeTpl?.id === t.id ? 'primary' : ''} onClick={() => openTemplate(t)}>{activeTpl?.id === t.id ? '✓ 当前已选用' : '选用此模板 / 去生成'}</button>
              {!templateHasOutput(t) && <button disabled={busyLocal} onClick={async () => {
                setBusyLocal(true);
                try {
                  const r = await api<{ template: ComfyTemplate; message: string }>(`/comfyui/templates/${t.id}/repair-outputs`, { method: 'POST' });
                  await refreshAll();
                  openTemplate(r.template);
                  onNotice(r.message);
                } catch (e) { onNotice(String(e instanceof Error ? e.message : e)); } finally { setBusyLocal(false); }
              }}>补全输出节点</button>}
              <button onClick={async () => { try { await api(`/comfyui/templates/${t.id}`, { method: 'DELETE' }); if (activeTpl?.id === t.id) setActiveTpl(null); await refreshAll(); } catch (e) { onNotice(String(e)); } }}>删除模板</button>
            </div>
          </div>)}
        </div>}
      </section>
    </div>

    {activeTpl && !showMapping && (
      <div className="row" style={{ marginTop: -4, marginBottom: 12, padding: '0 4px', fontSize: 'calc(12.5px * var(--font-scale))', color: 'var(--text-muted)', alignItems: 'center', gap: 10 }}>
        <span style={{ color: '#3ed9c5' }}>✓ 当前工作流：{activeTpl.name}</span>
        <span>（提示词、尺寸、帧数、种子与参考图槽位已自动完成映射，无需手动设置）</span>
        <button type="button" style={{ padding: '3px 10px', fontSize: 'inherit' }} onClick={() => setShowMapping(true)}>手动调整槽位映射</button>
      </div>
    )}
    {activeTpl && showMapping && <section className="panel stepSection step-teal" style={{ marginBottom: 14 }}>
      <div className="row space" style={{ marginBottom: 14 }}>
        <div>
          <h2 className="stepHead" style={{ margin: 0 }}><span className="stepBadge">③</span>槽位映射（手动调整）</h2>
        </div>
        <div className="row">
          <button type="button" onClick={() => setShowMapping(false)}>收起并隐藏槽位映射</button>
        </div>
      </div>
      <>
      {activeTpl.cloud_risk_nodes.length > 0 && <div className="panel" style={{ borderColor: '#d94f4f', background: 'rgba(217, 79, 79, 0.12)', marginBottom: 12 }}>
        <strong style={{ color: '#e05252' }}>⚠️ 检测到疑似云端 API 计费节点</strong>
        <p style={{ color: '#9c2b2b', fontSize: 13, marginBottom: 0 }}>{activeTpl.cloud_risk_nodes.map(n => `节点 ${n.node_id}（${n.class_type}）`).join('；')}。提交时系统会要求你再次确认扣费风险，绝不静默执行。</p>
      </div>}
      <div className="hint" style={{ marginBottom: 8 }}>提示：提示词、参考图、尺寸和种子会自动映射。若你的画布节点字段较特殊导致提示词写不进去，可展开此处在下拉框手动指定「正向提示词」对应的节点与字段。</div>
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
        <button className="primary" onClick={() => void saveMapping()} disabled={busyLocal}>▣ 保存映射设置</button>
      </div>
      </>
    </section>}



    <section className="panel stepSection step-amber" style={{ marginBottom: 14 }}>
      <h2 className="stepHead"><span className="stepBadge">④</span>选择镜头并提交本地生成</h2>
      {!activeTpl && <p className="hint">请先在上方「② 已导入的工作流模板」中选择一个工作流模板后再提交。</p>}
      {!project || !shots.length ? <p className="hint">请先在上方项目中心打开一个含镜头的项目（当前可选镜头数：{shots.length}）。</p> : <>
        <label className="field">目标镜头<select value={selectedShotId} onChange={e => setSelectedShotId(e.target.value)} style={{ fontSize: 'calc(12.5px * var(--font-scale))', lineHeight: 1.4, padding: '6px 8px', height: 'auto' }}>{shots.map((s, i) => <option key={s.id} value={s.id}>S{String(i + 1).padStart(3, '0')}：{s.action.slice(0, 30)}（{s.duration_ms / 1000}s）</option>)}</select></label>
        <details className="assetCard" style={{ margin: '10px 0' }}><summary>多镜头生成队列 · 已选 {batchShotIds.length}</summary><p className="hint">队列从上到下提交；可用 ↑ ↓ 调整顺序。每个镜头使用自己的提示词和参考图。</p>
          {batchShotIds.length > 0 && <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gridTemplateRows: `repeat(${Math.ceil(batchShotIds.length / 2)}, auto)`, gridAutoFlow: 'column', gap: 6, margin: '8px 0' }}>{batchShotIds.map((id, index) => { const s = shots.find(x => x.id === id); if (!s) return null; const shotIndex = shots.findIndex(x => x.id === id); return <div key={id} className="assetCard row space"><span><strong>{index + 1}.</strong> S{String(shotIndex + 1).padStart(3, '0')} · {s.action.slice(0, 48)}</span><span><button type="button" aria-label={`S${shotIndex + 1}上移`} disabled={index === 0} onClick={() => setBatchShotIds(ids => moveBatchOrder(ids, id, -1))}>↑</button> <button type="button" aria-label={`S${shotIndex + 1}下移`} disabled={index === batchShotIds.length - 1} onClick={() => setBatchShotIds(ids => moveBatchOrder(ids, id, 1))}>↓</button> <button type="button" onClick={() => setBatchShotIds(ids => ids.filter(x => x !== id))}>移除</button></span></div>; })}</div>}
          <strong className="hint">添加镜头</strong><div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gridTemplateRows: `repeat(${Math.ceil(shots.length / 2)}, auto)`, gridAutoFlow: 'column', gap: 5, marginTop: 6 }}>{shots.map((s, i) => <label key={s.id} className="row"><input type="checkbox" checked={batchShotIds.includes(s.id)} onChange={e => setBatchShotIds(e.target.checked ? [...batchShotIds, s.id] : batchShotIds.filter(id => id !== s.id))} />S{String(i + 1).padStart(3, '0')} · {s.action.slice(0, 48)}</label>)}</div>
          <button type="button" className="primary" disabled={!batchShotIds.length || busyLocal || !activeTpl || activeTpl.cloud_risk_nodes.length > 0 || shotQueue.queue.entries.some(x => x.status === 'pending' || x.status === 'running')} onClick={() => void submitBatch()}>按当前顺序启动队列</button>
          {shotQueue.queue.entries.length > 0 && <div style={{ marginTop: 10 }}><div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
            {shotQueue.queue.entries.some(x => x.status === 'pending' || x.status === 'running') && (shotQueue.queue.paused ? <button type="button" onClick={shotQueue.resume}>▶ 继续队列</button> : <button type="button" onClick={shotQueue.pause}>⏸ 暂停（当前镜头完成后）</button>)}
            <button type="button" onClick={shotQueue.cancelRemaining} disabled={!shotQueue.queue.entries.some(x => x.status === 'pending')}>取消剩余镜头</button>
            <button type="button" onClick={shotQueue.retryFailed} disabled={!shotQueue.queue.entries.some(x => x.status === 'failed')}>重试失败镜头</button>
            <button type="button" onClick={shotQueue.clear} disabled={shotQueue.queue.entries.some(x => x.status === 'running')}>清除队列记录</button>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gridTemplateRows: `repeat(${Math.ceil(shotQueue.queue.entries.length / 2)}, auto)`, gridAutoFlow: 'column', gap: 5, marginTop: 8 }}>
            {shotQueue.queue.entries.map((entry, i) => { const shotIndex = shots.findIndex(s => s.id === entry.shotId); const label = shotIndex >= 0 ? `S${String(shotIndex + 1).padStart(3, '0')}` : '镜头'; const statusLabel = { pending: '等待中', running: '生成中', succeeded: '完成', failed: '失败', cancelled: '已取消' }[entry.status]; return <div key={`${entry.shotId}-${i}`} className="hint">{i + 1}. {label} · {statusLabel}{entry.error ? ` · ${entry.error.slice(0, 80)}` : ''}</div>; })}
          </div></div>}
        </details>
        <PromptEditorBox
            key={selectedShotId}
            api={api}
            shotId={selectedShotId}
            actionText={currentShot?.action || ''}
            compileUrl={`/shots/${selectedShotId}/compiled-prompt?engine=comfy`}
            onPromptChange={setOverridePrompt}
          />
        <div className="grid two" style={{ marginTop: 10 }}>
          <label className="field" style={{ gridColumn: '1 / -1' }}>画面尺寸（分辨率档位，选择即生效并记忆保存）
            <select aria-label="画面尺寸档位" value={overrideSize} onChange={e => { setOverrideSize(e.target.value); try { localStorage.setItem('cinepilot_comfy_size', e.target.value); } catch { /* ignore */ } }}>
              <option value="">默认按项目画幅与工作流模板（16:9 → 1280×704，9:16 → 704×1280）</option>
              <optgroup label="横屏 16:9（宽 × 高）">
                <option value="640x352">640×352 · 极速试跑档（16:9，最快出片）</option>
                <option value="960x544">960×544 · 轻量快速档（16:9）</option>
                <option value="1280x704">1280×704 · 横屏高清推荐档（16:9，32 的倍数）</option>
                <option value="1344x768">1344×768 · 横屏原生高质档（H3 标准 16:9）</option>
                <option value="1920x1088">1920×1088 · 横屏 1080P 超清档（显存占用较大）</option>
              </optgroup>
              <optgroup label="竖屏 9:16（宽 × 高）">
                <option value="352x640">352×640 · 竖屏极速试跑档（9:16）</option>
                <option value="544x960">544×960 · 竖屏轻量快速档（9:16）</option>
                <option value="704x1280">704×1280 · 竖屏高清推荐档（9:16，32 的倍数）</option>
                <option value="768x1344">768×1344 · 竖屏原生高质档（H3 标准 9:16）</option>
                <option value="1088x1920">1088×1920 · 竖屏 1080P 超清档（显存占用较大）</option>
              </optgroup>
              <optgroup label="方屏 1:1">
                <option value="1024x1024">1024×1024 · 方屏标准档（1:1）</option>
              </optgroup>
            </select>
          </label>
          <label className="field">覆盖帧数 length（留空按镜头时长与帧网格自动换算）<input type="number" value={overrideLength} onChange={e => setOverrideLength(e.target.value)} placeholder={activeTpl?.model_family === 'minimax_h3' ? '17k+5，如 124' : '8n+1，如 121'} /></label>
          <label className="field">覆盖种子 seed（留空随机）<input type="number" value={overrideSeed} onChange={e => setOverrideSeed(e.target.value)} placeholder="随机" /></label>
        </div>
        <button className="primary" disabled={busyLocal || status?.online === false || !activeTpl} onClick={() => void submitLocal()}>{(activeTpl?.cloud_risk_nodes.length || 0) ? '⚠️ 承担风险并提交（含云端节点）' : '▶ 提交到 ComfyUI 生成（本地）'}</button>
        {gpuConfirm.skipped && <span className="hint" style={{ marginLeft: 8 }}>已开启不再提醒（不含云端扣费节点）<button type="button" style={{ marginLeft: 6 }} onClick={gpuConfirm.restoreReminders}>恢复提醒</button></span>}
        {status?.online === false && <span className="hint" style={{ marginLeft: 10 }}>ComfyUI 离线时不可提交</span>}
      </>}
    </section>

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
        {j.error_message && <div style={{ color: '#e05252', fontSize: 12, marginTop: 6, whiteSpace: 'pre-wrap' }}>{friendlyJobError(j.error_message)}</div>}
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

