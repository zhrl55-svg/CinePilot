import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import type { Shot, Project } from './types';
import { useGpuConfirm } from './gpuConfirm';
import { GpuStatusBar } from './GpuStatusBar';
import { PromptEditorBox } from './PromptEditorBox';
import { useShotGenerationQueue } from './useShotGenerationQueue';
import { BatchShotSelector } from './BatchShotSelector';
import { shotDisplayName } from './shotDisplayName';
import { VideoJobTiming } from './VideoJobTiming';

type TelaStatus = {
  online: boolean; ready?: boolean; base_url: string; source?: 'cinepilot_managed' | 'external' | 'offline';
  managed_pid?: number | null; version?: string | null; gpu?: string | null;
  vram_loaded?: boolean; vram_free_mb?: number; vram_total_mb?: number;
  jobs_in_progress?: number; jobs_queued?: number; renders?: number; idle_unload_seconds?: number;
  models?: string[];
  paths?: { tela_exe: string | null; tela_exe_found: boolean; models_dir: string; models_dir_found: boolean; api_key_configured: boolean };
  message: string; error_detail?: string;
};
type TelaJob = {
  id: string; project_id: string; shot_id: string; mode: string; remote_video_id: string | null;
  status: string; progress: number; compiled_prompt_text: string; error_message: string | null; poll_warning?: string | null;
  created_at: string; started_at?: string | null; finished_at?: string | null; request_payload?: Record<string, unknown>;
  result_files: { filename: string; local_path?: string; media_type: string; kind: string; download_url?: string; error?: string }[];
};
type TelaUpdateCheck = { installed: boolean; version: string; executable?: string; install_dir?: string; latest_version?: string; update_available?: boolean; check_ok: boolean; error?: string; release_url?: string };
type TelaUpdateJob = { id: string; status: string; progress?: number; message?: string; downloaded_bytes?: number; total_bytes?: number };
const TELA_UPDATE_JOB_KEY = 'cinepilot_tela_update_job';
function updateProgressLabel(job: TelaUpdateJob): string {
  if (job.status === 'queued') return '等待更新';
  if (job.progress === 15 && job.downloaded_bytes == null) return '正在下载或校验';
  return job.progress == null ? '正在更新' : `后台更新中 ${job.progress}%`;
}

const STATUS_TEXT: Record<string, string> = {
  queued: '排队中', running: '生成中', succeeded: '已完成', failed: '失败', cancelled: '已取消',
};


function SizeHint({ value }: { value: string }) {
  const m = /^\s*(\d+)\s*[xX×]\s*(\d+)\s*$/.exec(value || '');
  if (!m) return <small style={{ color: '#f0a63c', fontSize: 11 }}>格式应为 宽×高，例如 832x1472</small>;
  const w = Number(m[1]), h = Number(m[2]);
  if (w % 32 || h % 32 || w < 256 || h < 256) return <small style={{ color: '#f0a63c', fontSize: 11 }}>宽高须为 32 的倍数且 ≥256（当前 {w}×{h}）</small>;
  return <small style={{ color: '#3ed9c5', fontSize: 11 }}>✓ 有效尺寸 {w}×{h}（{((w * h) / 1e6).toFixed(2)} MP）</small>;
}

function gcd(a: number, b: number): number { return b ? gcd(b, a % b) : a; }

function paramsSummary(j: TelaJob): string {
  const rp = j.request_payload || {};
  const sizeRaw = String(rp.size || '').trim();
  const parts: string[] = [];
  if (sizeRaw.includes('x')) {
    const [w, h] = sizeRaw.split('x').map(n => parseInt(n, 10));
    if (w > 0 && h > 0) {
      const ratio = w / h;
      const std: [string, number][] = [['16:9', 16 / 9], ['9:16', 9 / 16], ['1:1', 1], ['4:3', 4 / 3], ['3:4', 3 / 4], ['21:9', 21 / 9]];
      const near = std.find(([, r]) => Math.abs(ratio - r) / r < 0.035);
      const d = gcd(w, h);
      parts.push(`画幅 ${near ? near[0] : `${w / d}:${h / d}`}`);
      parts.push(`分辨率 ${w}×${h}`);
    } else {
      parts.push(`尺寸 ${sizeRaw}`);
    }
  }
  const frames = Number(rp.frames);
  if (frames > 0) parts.push(`${frames} 帧（约 ${(frames / 24).toFixed(2)}s）`);
  if (rp.seed != null) parts.push(`seed ${rp.seed}`);
  if (rp.audio) parts.push(`音频 ${String(rp.audio) === 'none' ? '静音' : String(rp.audio)}`);
  if (rp.last_frame) parts.push(rp.first_frame ? '首帧+尾帧' : '尾帧锁定');
  else if (rp.first_frame) parts.push('首帧图');
  if (Array.isArray(rp.refs) && rp.refs.length) parts.push(`${rp.refs.length} 张参考图`);
  return parts.length ? parts.join(' · ') : '默认生成参数';
}

const SIZE_GROUPS: { label: string; options: { value: string; label: string }[] }[] = [
  {
    label: '横屏 16:9（宽 × 高，32 的倍数）',
    options: [
      { value: '640x352', label: '640×352 · 横屏极速试跑档（约 40 秒，最快验证）' },
      { value: '736x416', label: '736×416 · 横屏轻量档' },
      { value: '864x480', label: '864×480 · 横屏流畅档' },
      { value: '960x544', label: '960×544 · 横屏均衡档' },
      { value: '1024x576', label: '1024×576 · 横屏高清入门档' },
      { value: '1280x704', label: '1280×704 · 横屏高清推荐档' },
      { value: '1312x736', label: '1312×736 · 横屏原生高质档（约 105 秒）' },
      { value: '1344x768', label: '1344×768 · 横屏高质增强档' },
      { value: '1536x864', label: '1536×864 · 横屏准 2K 档（显存占用高）' },
      { value: '1920x1088', label: '1920×1088 · 横屏 1080P 档（显存占用高）' },
    ],
  },
  {
    label: '竖屏 9:16（宽 × 高，32 的倍数）',
    options: [
      { value: '352x640', label: '352×640 · 竖屏极速试跑档（约 40 秒，最快验证）' },
      { value: '384x704', label: '384×704 · 竖屏超轻量档' },
      { value: '448x768', label: '448×768 · 竖屏轻量档' },
      { value: '544x960', label: '544×960 · 竖屏流畅档' },
      { value: '576x1024', label: '576×1024 · 竖屏高清入门档' },
      { value: '640x1152', label: '640×1152 · 竖屏均衡档' },
      { value: '704x1248', label: '704×1248 · 竖屏高清推荐档' },
      { value: '704x1280', label: '704×1280 · 竖屏高清整倍数档' },
      { value: '736x1312', label: '736×1312 · 竖屏原生高质档（官方原生，约 105 秒）' },
      { value: '768x1344', label: '768×1344 · 竖屏高质增强档' },
      { value: '864x1536', label: '864×1536 · 竖屏准 2K 档（显存占用高）' },
      { value: '1088x1920', label: '1088×1920 · 竖屏 1080P 档（显存占用高）' },
    ],
  },
  {
    label: '方屏 1:1',
    options: [
      { value: '1024x1024', label: '1024×1024 · 方屏原生标准档（1:1）' },
    ],
  },
];
const SIZE_OPTIONS = SIZE_GROUPS.flatMap(g => g.options);

export function TelaPanel({ api, project, shots, confirmFn, onNotice }: {
  api: ApiFn; project: Project | null; shots: Shot[];
  confirmFn: (msg: string) => boolean; onNotice: (msg: string) => void;
}) {
  const [baseUrl, setBaseUrl] = useState('http://127.0.0.1:8765');
  const [status, setStatus] = useState<TelaStatus | null>(null);
  const [jobs, setJobs] = useState<TelaJob[]>([]);
  const [selectedShotId, setSelectedShotId] = useState('');
  const [batchShotIds, setBatchShotIds] = useState<string[]>([]);
  const [mode, setMode] = useState<'auto' | 't2va' | 'fl2va' | 'ref2va'>('auto');
  const [promptText, setPromptText] = useState('');
  const [promptDirty, setPromptDirty] = useState(false);
  const [useTemplate, setUseTemplate] = useState(true);
  const [overrideSize, setOverrideSize] = useState(() => { try { return localStorage.getItem('cinepilot_tela_size') || ''; } catch { return ''; } });
  const [customSizeMode, setCustomSizeMode] = useState(() => {
    try {
      const v = localStorage.getItem('cinepilot_tela_size') || '';
      return Boolean(v && !SIZE_OPTIONS.some(o => o.value === v));
    } catch { return false; }
  });
  useEffect(() => { try { localStorage.setItem('cinepilot_tela_size', overrideSize); } catch { /* ignore */ } }, [overrideSize]);
  const [overrideFrames, setOverrideFrames] = useState('');
  const [overrideSeed, setOverrideSeed] = useState('');
  const [audio, setAudio] = useState('generate');
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const [showLogs, setShowLogs] = useState(false);
  const [outputDir, setOutputDir] = useState(() => { try { return localStorage.getItem('cinepilot_tela_output_dir') || ''; } catch { return ''; } });
  const [defaultOutDir, setDefaultOutDir] = useState('');
  const [updateCheck, setUpdateCheck] = useState<TelaUpdateCheck | null>(null);
  const [updateJob, setUpdateJob] = useState<TelaUpdateJob | null>(null);
  const [updatePollError, setUpdatePollError] = useState('');
  useEffect(() => {
    api<{ settings: { tela_base_url?: string; tela_models_dir?: string } }>('/settings/local-engines')
      .then(r => {
        if (r.settings.tela_base_url) setBaseUrl(r.settings.tela_base_url);
      }).catch(() => { /* keep local defaults */ });
  }, [api]);
  useEffect(() => {
    try {
      if (outputDir.trim()) localStorage.setItem('cinepilot_tela_output_dir', outputDir.trim());
      else localStorage.removeItem('cinepilot_tela_output_dir');
    } catch { /* ignore */ }
  }, [outputDir]);
  useEffect(() => {
    api<{ default_path?: string }>('/tela/output-dir')
      .then(r => setDefaultOutDir(r.default_path || ''))
      .catch(() => { /* default placeholder is optional */ });
  }, [api]);
  const checkTelaUpdate = useCallback(async () => {
    try { setUpdateCheck(await api<TelaUpdateCheck>('/tela/update/check')); }
    catch (e) { setUpdateCheck({ installed: false, version: '', check_ok: false, error: e instanceof Error ? e.message : String(e) }); }
  }, [api]);
  useEffect(() => {
    void checkTelaUpdate();
    const timer = setInterval(() => { void checkTelaUpdate(); }, 6 * 60 * 60 * 1000);
    return () => clearInterval(timer);
  }, [checkTelaUpdate]);
  useEffect(() => {
    let active = true;
    const restore = async () => {
      let result: { job: TelaUpdateJob };
      try { result = await api('/tela/update'); }
      catch {
        let id = '';
        try { id = localStorage.getItem(TELA_UPDATE_JOB_KEY) || ''; } catch { /* 忽略存储限制 */ }
        if (!id) return;
        try { result = await api(`/tela/update/${encodeURIComponent(id)}`); } catch { return; }
      }
      if (active && result.job.id) setUpdateJob(result.job);
    };
    void restore();
    return () => { active = false; };
  }, [api]);
  useEffect(() => {
    if (!updateJob || !['running', 'queued'].includes(updateJob.status)) return;
    let active = true;
    let timer: number | undefined;
    let controller: AbortController | undefined;
    const id = updateJob.id;
    const poll = async () => {
      let finished = false;
      controller = new AbortController();
      const timeout = window.setTimeout(() => controller?.abort(), 12000);
      try {
        const result = await api<{ job: TelaUpdateJob }>(`/tela/update/${id}`, { signal: controller.signal });
        if (!active) return;
        setUpdatePollError('');
        setUpdateJob(result.job);
        if (['succeeded', 'failed'].includes(result.job.status)) {
          finished = true;
          try { localStorage.removeItem(TELA_UPDATE_JOB_KEY); } catch { /* 忽略存储限制 */ }
          onNotice(result.job.message || 'tela 更新已结束');
          await checkTelaUpdate();
          return;
        }
      } catch (e) {
        if (!active) return;
        if ((e as { status?: number }).status === 404) {
          finished = true;
          setUpdateJob(null);
          setUpdatePollError('更新任务已无法查询，请刷新页面检查 Tela 版本。');
          try { localStorage.removeItem(TELA_UPDATE_JOB_KEY); } catch { /* 忽略存储限制 */ }
          return;
        }
        setUpdatePollError('暂时无法获取更新进度，正在重试。');
      } finally {
        window.clearTimeout(timeout);
        if (active && !finished) timer = window.setTimeout(() => void poll(), 2000);
      }
    };
    void poll();
    return () => { active = false; controller?.abort(); window.clearTimeout(timer); };
  }, [api, updateJob?.id, updateJob?.status, checkTelaUpdate, onNotice]);

  const latestBaseUrl = useRef(baseUrl);
  useEffect(() => { latestBaseUrl.current = baseUrl; }, [baseUrl]);
  const refreshRequests = useRef(new Set<string>());
  const latestProjectId = useRef(project?.id);
  useEffect(() => { latestProjectId.current = project?.id; }, [project?.id]);

  const refreshAll = useCallback(async () => {
    const requestedUrl = baseUrl;
    const projectId = project?.id;
    const key = JSON.stringify([requestedUrl, projectId]);
    if (refreshRequests.current.has(key)) return;
    refreshRequests.current.add(key);
    const isCurrent = () => latestBaseUrl.current === requestedUrl && latestProjectId.current === projectId;
    try {
      await Promise.all([
        (async () => {
          try {
            const st = await api<TelaStatus>(`/tela/status?tela_base_url=${encodeURIComponent(requestedUrl)}`);
            if (isCurrent()) setStatus(st);
          } catch { /* 保留上次服务状态 */ }
        })(),
        (async () => {
          try {
            const j = await api<{ items: TelaJob[] }>('/tela/jobs' + (projectId ? `?project_id=${projectId}&` : '?') + `tela_base_url=${encodeURIComponent(requestedUrl)}`);
            if (isCurrent()) setJobs(j.items);
          } catch { /* 保留上次进度，下次自动重试 */ }
        })(),
      ]);
    } finally { refreshRequests.current.delete(key); }
  }, [api, baseUrl, project?.id]);

  const updateTela = async () => {
    if (!updateCheck?.update_available || !updateCheck.latest_version) return;
    if (!confirmFn(`发现 tela 新版 ${updateCheck.latest_version}（当前 ${updateCheck.version}）。\n原安装目录：${updateCheck.install_dir || updateCheck.executable || '更新前自动检测'}\n将下载并校验官方包，在原目录替换程序文件，保留模型目录。现在更新吗？`)) return;
    try {
      const started = await api<{ job: TelaUpdateJob }>('/tela/update', { method: 'POST', body: JSON.stringify({ confirm: true }) });
      setUpdatePollError('');
      try { localStorage.setItem(TELA_UPDATE_JOB_KEY, started.job.id); } catch { /* 忽略存储限制 */ }
      setUpdateJob(started.job);
    } catch (e) { onNotice('tela 更新失败：' + (e instanceof Error ? e.message : String(e))); }
  };

  useEffect(() => {
    void refreshAll();
    const timer = setInterval(() => { void refreshAll(); }, 4000);
    return () => clearInterval(timer);
  }, [refreshAll]);

  useEffect(() => {
    if (!selectedShotId && shots[0]) setSelectedShotId(shots[0].id);
  }, [shots, selectedShotId]);

  const currentShot = shots.find(s => s.id === selectedShotId);

  const savePromptToShot = async (en: string, cn: string) => {
    if (!currentShot || !en.trim()) return;
    // Read latest version from server to satisfy optimistic-lock check
    const list = await api<Shot[]>(`/projects/${currentShot.project_id}/shots`);
    const fresh = list.find(s => s.id === currentShot.id) || currentShot;
    const changes: Record<string, unknown> = { director_notes: en.trim() };
    if (cn.trim()) changes.action = cn.trim();
    await api(`/shots/${fresh.id}`, { method: 'PATCH', body: JSON.stringify({ expected_version: fresh.version, changes }) });
  };

  // When the shot changes, prefill the prompt box from the shot's action unless the user edited it.
  // Prefer director-notes visual prompt (English cinematic prompt from MV planner) when available.
  const shotDefaultPrompt = (s: Shot | undefined) => {
    if (!s) return '';
    const notes = (s.director_notes || '').trim();
    if (notes.length >= 40 && notes.split(/\s+/).length >= 8 && /^[A-Za-z]/.test(notes)) return notes;
    return '';
  };
  useEffect(() => {
    if (!promptDirty) setPromptText(shotDefaultPrompt(currentShot));
  }, [currentShot?.id, currentShot?.action, currentShot?.director_notes, promptDirty]);

  const startServer = async () => {
    setStarting(true);
    onNotice('正在后台无窗口启动 tela serve（--start-free，不占显存，首个任务才加载权重）…');
    try {
      const r = await api<{ message: string; online: boolean; managed?: boolean }>('/tela/server/start', {
        method: 'POST', body: JSON.stringify({ tela_base_url: baseUrl, timeout_s: 90 }),
      });
      onNotice(r.message);
      await refreshAll();
    } catch (e) {
      onNotice('后台启动失败：' + (e instanceof Error ? e.message : String(e)));
    } finally { setStarting(false); }
  };

  const stopServer = async () => {
    if (!confirmFn('确认停止由 CinePilot 在后台拉起的 tela serve 进程吗？（只会停止 CinePilot 自己启动的进程，绝不影响你自己启动的服务）')) return;
    setStopping(true);
    try {
      const r = await api<{ message: string }>('/tela/server/stop', { method: 'POST', body: JSON.stringify({ tela_base_url: baseUrl }) });
      onNotice(r.message);
      await refreshAll();
    } catch (e) { onNotice('停止失败：' + (e instanceof Error ? e.message : String(e))); } finally { setStopping(false); }
  };

  const toggleLogs = async () => {
    const next = !showLogs;
    setShowLogs(next);
    if (next) {
      try {
        const lg = await api<{ lines: string[] }>(`/tela/server/logs?tela_base_url=${encodeURIComponent(baseUrl)}`);
        setLogs(lg.lines);
      } catch { setLogs([]); }
    }
  };

  const pickOutputDir = async () => {
    try {
      const r = await api<{ path?: string }>('/tela/pick-output-dir', { method: 'POST' });
      if (r.path) { setOutputDir(r.path); onNotice('视频输出路径已设为：' + r.path); }
    } catch (e) { onNotice('选择输出文件夹失败：' + (e instanceof Error ? e.message : String(e))); }
  };

  const buildOverrides = () => {
    const o: Record<string, unknown> = { mode, audio, use_h3_template: useTemplate };
    // Only override when the user edited the text; otherwise the backend compiles the English H3 template
    // (English visual prompt + English character/scene card descriptions).
    if (promptText.trim()) o.prompt = promptText.trim();
    if (overrideSize.trim()) o.size = overrideSize.trim();
    if (overrideFrames.trim()) o.frames = Number(overrideFrames);
    if (overrideSeed.trim()) o.seed = Number(overrideSeed);
    return o;
  };

  const shotQueue = useShotGenerationQueue({
    api, engine: 'tela', projectId: project?.id || '__no_project__', serviceUrl: baseUrl, onNotice,
    submit: async shotId => {
      const overrides = buildOverrides();
      // The visible prompt editor belongs to the selected shot; batch jobs compile individually.
      delete overrides.prompt;
      const job = await api<{ id: string }>('/tela/jobs', { method: 'POST', body: JSON.stringify({ shot_id: shotId, overrides, confirm_local_gpu: true, tela_base_url: baseUrl, output_dir: outputDir.trim() || undefined }) });
      await refreshAll();
      return job;
    },
  });

  const submit = async () => {
    if (!selectedShotId) { onNotice('请先选择目标镜头'); return; }
    const shot = currentShot;
    const label = shot ? `「${shot.action.slice(0, 24)}」` : selectedShotId;
    const msg = `即将把镜头 ${label} 提交到本地 tela（MiniMax-H3，${baseUrl}）生成，会占用本机 GPU 约 2 分钟（3 秒 0.92MP）。\n` +
      (status?.online ? '' : '\n服务当前未启动：提交时会自动在后台拉起 tela serve（无窗口、懒加载权重）。\n') +
      '\n确认提交生成吗？';
    const okConfirm = isTestMode ? confirmFn(msg) : await gpuConfirm.askGpuConfirm(msg, true);
    if (!okConfirm) return;
    setBusy(true);
    try {
      // Flush blur-triggered translation and persist prompt edits onto the shot before submitting
      const enForSubmit = (document.querySelector('textarea[aria-label="生成英文提示词"]') as HTMLTextAreaElement | null)?.value || promptText;
      const cnForSubmit = (document.querySelector('textarea[aria-label="生成中文提示词"]') as HTMLTextAreaElement | null)?.value || '';
      if (enForSubmit.trim()) {
        try { await savePromptToShot(enForSubmit.trim(), cnForSubmit.trim()); } catch { /* non-fatal */ }
        await new Promise(r => setTimeout(r, 120));
      }
      await api('/tela/jobs', {
        method: 'POST',
        body: JSON.stringify({ shot_id: selectedShotId, overrides: { ...buildOverrides(), prompt: enForSubmit.trim() || promptText.trim() }, confirm_local_gpu: true, tela_base_url: baseUrl, output_dir: outputDir.trim() || undefined }),
      });
      onNotice('任务已提交到本地 tela，正在后台跟踪进度（约 2 分钟）' + (outputDir.trim() ? `；生成后保存到 ${outputDir.trim()}` : ''));
      await refreshAll();
    } catch (e) { onNotice('提交失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  const submitBatch = async () => {
    if (!batchShotIds.length) return;
    if (shotQueue.queue.entries.some(item => item.status === 'pending' || item.status === 'running')) { onNotice('当前队列尚未结束，请先继续、暂停或取消剩余任务'); return; }
    const ok = isTestMode ? confirmFn(`将按分镜顺序把 ${batchShotIds.length} 个镜头加入本地 tela 生成队列，沿用当前模式和参数。继续？`) : await gpuConfirm.askGpuConfirm(`将按分镜顺序把 ${batchShotIds.length} 个镜头加入本地 tela 生成队列，沿用当前模式和参数。`, true);
    if (!ok) return;
    shotQueue.start(batchShotIds);
    setBatchShotIds([]);
  };

  const cancelJob = async (id: string) => {
    try {
      await api(`/tela/jobs/${id}/cancel?tela_base_url=${encodeURIComponent(baseUrl)}`, { method: 'POST' });
      onNotice('已取消跟踪任务');
      await refreshAll();
    } catch (e) { onNotice(e instanceof Error ? e.message : String(e)); }
  };

  const gpuConfirm = useGpuConfirm('cinepilot_tela_skip_gpu_confirm');
  const isTestMode = Boolean(import.meta.env?.MODE === 'test');

  return <div className="telaCompactPage">
    {gpuConfirm.modal}
    <GpuStatusBar api={api} onNotice={onNotice} extra={<>
      <input style={{ maxWidth: 210, flex: '0 1 210px', minWidth: 150, padding: '5px 10px' }} value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:8765" aria-label="tela 服务地址" />
      <button style={{ padding: '5px 10px' }} onClick={() => void refreshAll()}>刷新</button>
      {!status?.online && <button className="primary" style={{ padding: '5px 10px' }} disabled={starting} onClick={() => void startServer()}>{starting ? '后台启动中…' : '▶ 后台启动 tela serve（无窗口）'}</button>}
      {status?.online && status.source === 'cinepilot_managed' && <button style={{ padding: '5px 10px' }} disabled={stopping} onClick={() => void stopServer()}>{stopping ? '停止中…' : '■ 停止后台 tela serve'}</button>}
      {status?.source === 'cinepilot_managed' && <button style={{ padding: '5px 10px' }} onClick={() => void toggleLogs()}>{showLogs ? '收起日志' : '日志'}</button>}
    </>}>
      {status && !status.online && <p className="hint" style={{ color: '#e0a43a', margin: '6px 0 0' }}>{status.message}</p>}
      {status?.paths && (!status.paths.tela_exe_found || !status.paths.models_dir_found) && <p className="hint" style={{ color: '#d64545', margin: '6px 0 0' }}>
        诊断：tela.exe {status.paths.tela_exe_found ? '已找到' : '未找到'}；模型目录 {status.paths.models_dir_found ? '正常' : '不存在'}
      </p>}
      {showLogs && <pre className="logBox" style={{ marginTop: 8 }}>{logs.join('\n') || '暂无后台日志'}</pre>}
    </GpuStatusBar>

    {updateCheck?.update_available && <section className="panel" style={{ margin: '0 0 12px', borderColor: 'var(--accent, #7c6cff)' }}>
      <div className="row space" style={{ flexWrap: 'wrap', gap: 10 }}>
        <div><strong>发现 tela 新版本 {updateCheck.latest_version}</strong><div className="hint">当前版本 {updateCheck.version}。更新仅在你确认后开始，下载官方包并校验官方清单中的 SHA-256。</div>
          {updateCheck.install_dir && <div className="hint">原安装目录：{updateCheck.install_dir}</div>}</div>
        <div className="row"><a href={updateCheck.release_url || 'https://github.com/sfumato-ai/tela/releases'} target="_blank" rel="noreferrer">查看官方发布</a><button className="primary" disabled={updateJob?.status === 'running' || updateJob?.status === 'queued'} onClick={() => void updateTela()}>{updateJob && ['running', 'queued'].includes(updateJob.status) ? updateProgressLabel(updateJob) : '确认并后台更新 tela'}</button></div>
      </div>
    </section>}
    {updateJob?.message && <p className="hint" role="status" style={{ color: updateJob.status === 'failed' ? '#d64545' : undefined }}>
      {['running', 'queued'].includes(updateJob.status) ? `${updateProgressLabel(updateJob)} · ` : ''}{updateJob.message}
    </p>}
    {updatePollError && <p className="hint" role="status">{updatePollError}</p>}
    {updateCheck && !updateCheck.check_ok && <p className="hint" style={{ color: '#d64545' }}>tela 版本检查暂不可用：{updateCheck.error}</p>}

    <section className="panel stepSection step-purple" style={{ marginBottom: 14 }}>
      <h2 className="stepHead"><span className="stepBadge">①</span>选择镜头与生成参数</h2>
      {!project || !shots.length ? <p className="hint">请先在「项目中心」打开一个含镜头的项目（当前可选镜头数：{shots.length}）。</p> : <>
        <div className="telaInlineRow">
          <span className="telaRowLabel">生成模式</span>
          <select aria-label="生成模式" value={mode} onChange={e => { setMode(e.target.value as 'auto' | 't2va' | 'fl2va' | 'ref2va'); }}>
            <option value="auto">自动（按参考图自动匹配 FL2VA/Ref2VA/T2VA）</option>
            <option value="fl2va">首尾帧模式 FL2VA（锁定首帧尾帧）</option>
            <option value="ref2va">参考图模式 Ref2VA（人物/风格参考）</option>
            <option value="t2va">文生视频 T2VA（不使用参考图）</option>
          </select>
        </div>
        <details className="assetCard" style={{ margin: '8px 0' }}><summary>多镜头生成队列 · 已选 {batchShotIds.length}</summary><p className="hint">队列从上到下提交；可用 ↑ ↓ 调整顺序。每个镜头使用自己的提示词和参考图。</p>
          <BatchShotSelector shots={shots} ids={batchShotIds} setIds={setBatchShotIds} />
          <button type="button" className="primary" disabled={!batchShotIds.length || busy || shotQueue.queue.entries.some(x => x.status === 'pending' || x.status === 'running')} onClick={() => void submitBatch()}>按当前顺序启动队列</button>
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
        <div className="telaInlineRow">
          <span className="telaRowLabel">目标镜头</span>
          <select aria-label="目标镜头" value={selectedShotId} onChange={e => { setSelectedShotId(e.target.value); setPromptDirty(false); }}
            style={{ fontSize: 'calc(12.5px * var(--font-scale))', lineHeight: 1.4, padding: '5px 8px', height: 'auto' }}>
            {shots.map((s, i) => <option key={s.id} value={s.id}>S{String(i + 1).padStart(3, '0')}：{shotDisplayName(s, i)}（{s.duration_ms / 1000}s）</option>)}
          </select>
          <label className="hint" style={{ display: 'inline-flex', alignItems: 'center', gap: 5, marginLeft: 'auto', whiteSpace: 'nowrap', marginBottom: 0 }}>
            <input type="checkbox" checked={useTemplate} onChange={e => setUseTemplate(e.target.checked)} />
            用 H3 六段式模板编译（手动改写后以你的文本为准）
          </label>
        </div>

        <PromptEditorBox
          key={`${selectedShotId}-${useTemplate}`}
          api={api}
          shotId={selectedShotId}
          revision={currentShot?.version}
          initialVisual={currentShot?.director_notes}
          actionText={currentShot?.action || ''}
          compileUrl={`/shots/${selectedShotId}/compiled-prompt?engine=tela&template=${useTemplate}&generation_mode=${mode}`}
          onPromptChange={p => setPromptText(p)}
          onSaveToShot={async (en, cn) => {
            try { await savePromptToShot(en, cn); } catch (e) { onNotice('保存提示词失败：' + (e instanceof Error ? e.message : String(e))); throw e; }
          }}
        />
        {mode === 'fl2va' && <p className="hint" style={{ marginBottom: 8 }}>首尾帧图请在「分镜编辑器 → 镜头参考图」中把对应图片的角色设为「首帧」或「尾帧」，提交时会通过 tela 的 first_frame / last_frame 参数严格锁定画面第一帧与最后一帧。</p>}

        <div className="telaInlineGridTwo">
          <div className="telaInlineRow">
            <span className="telaRowLabel">画面尺寸</span>
            <select aria-label="画面尺寸档位" value={customSizeMode ? '__custom' : overrideSize} onChange={e => {
              const v = e.target.value;
              if (v === '__custom') {
                setCustomSizeMode(true);
                if (!overrideSize) setOverrideSize('736x1312');
              } else {
                setCustomSizeMode(false);
                setOverrideSize(v);
              }
            }}>
              <option value="">默认按项目画幅（16:9 → 1312×736，9:16 → 736×1312）</option>
              {SIZE_GROUPS.map(g => <optgroup key={g.label} label={g.label}>
                {g.options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
              </optgroup>)}
              <option value="__custom">自定义尺寸（宽×高，须为 32 的倍数）…</option>
            </select>
          </div>
          <div className="telaInlineRow">
            <span className="telaRowLabel">覆盖帧数</span>
            <input aria-label="覆盖帧数" type="number" value={overrideFrames} onChange={e => setOverrideFrames(e.target.value)} placeholder="留空自动（17k+5，如 73）" title="留空按镜头时长自动换算（17k+5 @24fps，实测下限 73 帧）" />
          </div>
          {customSizeMode && <div className="telaInlineRow">
            <span className="telaRowLabel">自定义尺寸</span>
            <input aria-label="自定义尺寸" value={overrideSize} onChange={e => setOverrideSize(e.target.value)} placeholder="如 832x1472（32 的倍数）" />
            {overrideSize && <SizeHint value={overrideSize} />}
          </div>}
          <div className="telaInlineRow">
            <span className="telaRowLabel">覆盖种子</span>
            <input aria-label="覆盖种子" type="number" value={overrideSeed} onChange={e => setOverrideSeed(e.target.value)} placeholder="留空随机" />
          </div>
          <div className="telaInlineRow">
            <span className="telaRowLabel">音频</span>
            <select aria-label="音频" value={audio} onChange={e => setAudio(e.target.value)}>
              <option value="generate">generate · 生成同步音频/语音</option>
              <option value="none">none · 静音</option>
            </select>
          </div>
        </div>

        <div className="row" style={{ marginTop: 8, marginBottom: 2, flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
          <button className="primary" disabled={busy} onClick={() => void submit()}>{busy ? '提交中…' : '▶ 提交到 tela 生成（本地）'}</button>
          {gpuConfirm.skipped && <span className="hint" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginBottom: 0 }}>
            已开启「提交本地视频不再提醒」<button type="button" onClick={gpuConfirm.restoreReminders}>恢复提醒</button>
          </span>}
          {status?.online === false && <span className="hint">服务离线时提交会自动后台拉起 tela serve</span>}
          <span className="hint" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginBottom: 0, flexWrap: 'wrap' }}>
            视频输出路径
            <input aria-label="视频输出路径" value={outputDir} onChange={e => setOutputDir(e.target.value)}
              placeholder={defaultOutDir || '默认（data/tela_outputs）'}
              style={{ width: 220, flex: '0 1 220px', maxWidth: '100%', padding: '5px 8px', fontSize: 'calc(12.5px * var(--font-scale))' }} />
            <button type="button" style={{ padding: '5px 10px' }} onClick={() => void pickOutputDir()}>选择文件夹…</button>
            {outputDir.trim() && <button type="button" style={{ padding: '5px 10px' }} onClick={() => setOutputDir('')}>默认</button>}
          </span>
        </div>


      </>}
    </section>

    <section className="panel stepSection step-blue">
      <div className="row space" style={{ marginBottom: 14 }}><h2 className="stepHead" style={{ margin: 0 }}><span className="stepBadge">②</span>本地 tela 生成记录（每 4 秒自动刷新进度）</h2><button onClick={() => void refreshAll()}>手动刷新</button></div>
      {jobs.length === 0 ? <p className="hint">暂无本地 tela 生成记录。</p> : jobs.map(j => <div key={j.id} className="assetCard" style={{ marginBottom: 10 }}>
        <div className="row space">
          <strong>{(() => {
            const idx = shots.findIndex(s => s.id === j.shot_id);
            const sc = idx >= 0 ? shots[idx] : undefined;
            return `${idx >= 0 ? 'S' + String(idx + 1).padStart(3, '0') : '镜头 ' + j.shot_id.slice(0, 6)} · ${sc ? sc.action.slice(0, 36) : j.compiled_prompt_text.slice(0, 36)}`;
          })()}</strong>
          <span className="tag">{STATUS_TEXT[j.status] || j.status}{['queued', 'running'].includes(j.status) ? ` ${j.progress}%` : ''}</span>
        </div>
        <div className="hint" style={{ marginTop: 3 }}>{paramsSummary(j)}</div>
        <div className="hint" style={{ fontSize: 11, opacity: 0.8 }}><VideoJobTiming job={j} /> · 任务 {j.id.slice(0, 8)}{j.remote_video_id ? ' · 远端 ' + j.remote_video_id.slice(0, 14) : ''}</div>
        <details style={{ marginTop: 4 }}>
          <summary className="hint" style={{ cursor: 'pointer', fontSize: 12 }}>查看提交的完整提示词</summary>
          <pre className="output" style={{ maxHeight: 160, fontSize: 12, whiteSpace: 'pre-wrap' }}>{j.compiled_prompt_text}</pre>
        </details>
        {j.poll_warning && ['queued', 'running'].includes(j.status) && <div role="status" className="hint" style={{ marginTop: 6 }}>{j.poll_warning}</div>}
        {j.error_message && !(['queued', 'running'].includes(j.status) && j.error_message.startsWith('查询 tela 任务进度失败：')) && <div style={{ color: j.status === 'cancelled' ? '#ffd08a' : '#ff9b9b', fontSize: 12, marginTop: 6 }}>{j.error_message}</div>}
        {['queued', 'running'].includes(j.status) && <div className="row" style={{ marginTop: 8 }}><button onClick={() => void cancelJob(j.id)}>取消跟踪</button></div>}
        {j.result_files.length > 0 && <div className="row" style={{ marginTop: 10, alignItems: 'flex-start' }}>
          {j.result_files.map((f, i) => <div key={i} style={{ maxWidth: 360 }}>
            {f.download_url && f.kind === 'video' && <video src={f.download_url} controls width="320" style={{ borderRadius: 8, background: '#000' }} />}
            <div className="hint" style={{ wordBreak: 'break-all' }}>{f.filename}{f.local_path ? <><br />保存路径：{f.local_path}</> : (f.error || '')}</div>
          </div>)}
        </div>}
      </div>)}
    </section>
  </div>;
}
