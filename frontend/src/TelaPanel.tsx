import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import type { Shot, Project } from './types';
import { useGpuConfirm } from './gpuConfirm';
import { GpuStatusBar } from './GpuStatusBar';
import { PromptEditorBox } from './PromptEditorBox';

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
  status: string; progress: number; compiled_prompt_text: string; error_message: string | null;
  created_at: string; request_payload?: Record<string, unknown>;
  result_files: { filename: string; local_path?: string; media_type: string; kind: string; download_url?: string; error?: string }[];
};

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
  const [mode, setMode] = useState<'auto' | 't2va' | 'fl2va' | 'ref2va'>('auto');
  const [shotRefsMode, setShotRefsMode] = useState('');
  const [promptText, setPromptText] = useState('');
  const [promptDirty, setPromptDirty] = useState(false);
  const [useTemplate, setUseTemplate] = useState(true);
  const [refsText, setRefsText] = useState('');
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

  const latestBaseUrl = useRef(baseUrl);
  useEffect(() => { latestBaseUrl.current = baseUrl; }, [baseUrl]);

  const refreshAll = useCallback(async () => {
    const requestedUrl = baseUrl;
    try {
      const st = await api<TelaStatus>(`/tela/status?tela_base_url=${encodeURIComponent(requestedUrl)}`);
      if (latestBaseUrl.current === requestedUrl) setStatus(st);
    } catch (e) {
      if (latestBaseUrl.current === requestedUrl) {
        setStatus({ online: false, base_url: requestedUrl, message: e instanceof Error ? e.message : String(e) });
      }
    }
    try {
      const j = await api<{ items: TelaJob[] }>('/tela/jobs' + (project ? `?project_id=${project.id}&` : '?') + `tela_base_url=${encodeURIComponent(requestedUrl)}`);
      if (latestBaseUrl.current === requestedUrl) setJobs(j.items);
    } catch { /* ignore polling errors */ }
  }, [api, baseUrl, project?.id]);

  useEffect(() => {
    void refreshAll();
    const timer = setInterval(() => { void refreshAll(); }, 4000);
    return () => clearInterval(timer);
  }, [refreshAll]);

  useEffect(() => {
    if (!selectedShotId && shots[0]) setSelectedShotId(shots[0].id);
  }, [shots, selectedShotId]);

  const currentShot = shots.find(s => s.id === selectedShotId);

  const savePromptToShot = async (en: string, cn: string, silent = false) => {
    if (!currentShot || !en.trim()) return;
    // Read latest version from server to satisfy optimistic-lock check
    const list = await api<Shot[]>(`/projects/${currentShot.project_id}/shots`);
    const fresh = list.find(s => s.id === currentShot.id) || currentShot;
    const changes: Record<string, unknown> = { director_notes: en.trim() };
    if (cn.trim()) changes.action = cn.trim();
    await api(`/shots/${fresh.id}`, { method: 'PATCH', body: JSON.stringify({ expected_version: fresh.version, changes }) });
    if (!silent) onNotice('已保存提示词到当前镜头（英文写入英文提示词字段，中文写入镜头描述）');
  };

  // Read reference roles of the currently selected shot so the panel shows what Auto will pick.
  useEffect(() => {
    if (!selectedShotId) { setShotRefsMode(''); return; }
    let alive = true;
    api<{ items: { role: string; original_name: string }[] }>(`/shots/${selectedShotId}/reference-images`)
      .then(r => {
        if (!alive) return;
        const items = r.items || [];
        const hasKey = items.some(i => i.role === 'first_frame' || i.role === 'last_frame');
        if (mode === 'auto') {
          if (hasKey) setShotRefsMode(`自动识别 → 首尾帧模式 FL2VA（${items.filter(i => i.role === 'first_frame').map(i => '首帧：' + i.original_name).concat(items.filter(i => i.role === 'last_frame').map(i => '尾帧：' + i.original_name)).join('、')}）`);
          else if (items.length) setShotRefsMode(`自动识别 → 参考图模式 Ref2VA（共 ${items.length} 张参考图）`);
          else setShotRefsMode('当前镜头未挂参考图 → 文生视频 T2VA');
        } else {
          setShotRefsMode('');
        }
      })
      .catch(() => { if (alive) setShotRefsMode(''); });
    return () => { alive = false; };
  }, [selectedShotId, mode, api]);

  // When the shot changes, prefill the prompt box from the shot's action unless the user edited it.
  // Prefer director-notes visual prompt (English cinematic prompt from MV planner) when available.
  const shotDefaultPrompt = (s: Shot | undefined) => {
    if (!s) return '';
    const notes = (s.director_notes || '').trim();
    if (notes.length >= 40 && notes.split(/\s+/).length >= 8 && /^[A-Za-z]/.test(notes)) return notes;
    return s.action || '';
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

  const buildOverrides = () => {
    const o: Record<string, unknown> = { mode, audio, use_h3_template: useTemplate };
    // Only override when the user edited the text; otherwise the backend compiles the English H3 template
    // (English visual prompt + English character/scene card descriptions).
    if (promptText.trim()) o.prompt = promptText.trim();
    if (mode === 'ref2va') {
      const refs = refsText.split(/[\r\n,;]+/).map(s => s.trim()).filter(Boolean);
      if (refs.length) o.refs = refs;
    }
    if (overrideSize.trim()) o.size = overrideSize.trim();
    if (overrideFrames.trim()) o.frames = Number(overrideFrames);
    if (overrideSeed.trim()) o.seed = Number(overrideSeed);
    return o;
  };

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
        try { await savePromptToShot(enForSubmit.trim(), cnForSubmit.trim(), true); } catch { /* non-fatal */ }
        await new Promise(r => setTimeout(r, 120));
      }
      await api('/tela/jobs', {
        method: 'POST',
        body: JSON.stringify({ shot_id: selectedShotId, overrides: { ...buildOverrides(), prompt: enForSubmit.trim() || promptText.trim() }, confirm_local_gpu: true, tela_base_url: baseUrl }),
      });
      onNotice('任务已提交到本地 tela，正在后台跟踪进度（约 2 分钟）');
      await refreshAll();
    } catch (e) { onNotice('提交失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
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
    <GpuStatusBar api={api} onNotice={onNotice} />
    {gpuConfirm.skipped && <div className="hint" style={{ marginBottom: 8 }}>已开启「提交本地视频不再提醒」<button type="button" style={{ marginLeft: 8 }} onClick={gpuConfirm.restoreReminders}>恢复提醒</button></div>}
    <div className="panel telaStatusCompact" style={{ marginBottom: 10, padding: '10px 12px' }}>
      <div className="row space" style={{ gap: 10, flexWrap: 'wrap' }}>
        <div className="row" style={{ gap: 8, alignItems: 'center' }}>
          <strong style={{ fontSize: 15 }}>🎞️ 本地 tela · MiniMax-H3</strong>
          <span className="tag" style={{ background: status?.online ? '#1f6e4a' : '#6e3a3a', margin: 0 }}>{status?.online ? '● 在线' : '○ 离线'}</span>
          {status?.online && status.source === 'cinepilot_managed' && <span className="tag" style={{ background: '#245a8a', margin: 0 }}>CinePilot 后台进程 (PID {status.managed_pid})</span>}
          {status?.online && <span className="tag" style={{ margin: 0 }}>{status.vram_loaded ? `权重已加载（显存剩 ${status.vram_free_mb ?? '?'} MB）` : '权重未加载（懒加载）'}</span>}
          {status?.online && <span className="hint">队列 {status.jobs_in_progress ?? 0}/{status.jobs_queued ?? 0}</span>}
        </div>
        <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
          <input style={{ maxWidth: 220, padding: '5px 10px' }} value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:8765" aria-label="tela 服务地址" />
          <button style={{ padding: '5px 10px' }} onClick={() => void refreshAll()}>刷新</button>
          {!status?.online && <button className="primary" style={{ padding: '5px 10px' }} disabled={starting} onClick={() => void startServer()}>{starting ? '后台启动中…' : '▶ 后台启动 tela serve（无窗口）'}</button>}
          {status?.online && status.source === 'cinepilot_managed' && <button style={{ padding: '5px 10px' }} disabled={stopping} onClick={() => void stopServer()}>{stopping ? '停止中…' : '■ 停止后台 tela serve'}</button>}
          {status?.source === 'cinepilot_managed' && <button style={{ padding: '5px 10px' }} onClick={() => void toggleLogs()}>{showLogs ? '收起日志' : '日志'}</button>}
        </div>
      </div>
      {status && !status.online && <p className="hint" style={{ color: '#e0a43a', margin: '6px 0 0' }}>{status.message}</p>}
      {status?.paths && (!status.paths.tela_exe_found || !status.paths.models_dir_found) && <p className="hint" style={{ color: '#d64545', margin: '6px 0 0' }}>
        诊断：tela.exe {status.paths.tela_exe_found ? '已找到' : '未找到'}；模型目录 {status.paths.models_dir_found ? '正常' : '不存在'}
      </p>}
      {showLogs && <pre className="logBox" style={{ marginTop: 8 }}>{logs.join('\n') || '暂无后台日志'}</pre>}
    </div>

    <section className="panel stepSection step-purple" style={{ marginBottom: 14 }}>
      <h2 className="stepHead"><span className="stepBadge">①</span>选择镜头与生成参数</h2>
      {!project || !shots.length ? <p className="hint">请先在「项目中心」打开一个含镜头的项目（当前可选镜头数：{shots.length}）。</p> : <>
        <div className="grid two">
          <label className="field">生成模式
            <select value={mode} onChange={e => { setMode(e.target.value as 'auto' | 't2va' | 'fl2va' | 'ref2va'); }}>
              <option value="auto">自动（按分镜编辑器的镜头参考图自动匹配：有首尾帧走 FL2VA，有参考图走 Ref2VA，无图走文生）</option>
              <option value="fl2va">首尾帧模式 FL2VA（严格锁定画面首帧和尾帧，用分镜编辑器里标的首帧/尾帧）</option>
              <option value="ref2va">参考图模式 Ref2VA（参考图仅作人物/风格参考，不锁定具体首尾帧）</option>
              <option value="t2va">文生视频 T2VA（纯文字生成，不使用镜头参考图）</option>
            </select>
          </label>
          <label className="field">目标镜头
            <select value={selectedShotId} onChange={e => { setSelectedShotId(e.target.value); setPromptDirty(false); }}>
              {shots.map((s, i) => <option key={s.id} value={s.id}>S{String(i + 1).padStart(3, '0')}：{s.action.slice(0, 40)}（{s.duration_ms / 1000}s）</option>)}
            </select>
          </label>
        </div>

        <PromptEditorBox
          key={`${selectedShotId}-${useTemplate}`}
          api={api}
          shotId={selectedShotId}
          actionText={currentShot?.action || ''}
          compileUrl={`/shots/${selectedShotId}/compiled-prompt?engine=tela&template=${useTemplate}`}
          onPromptChange={p => setPromptText(p)}
          onSaveToShot={async (en, cn) => {
            try { await savePromptToShot(en, cn); } catch (e) { onNotice('保存提示词失败：' + (e instanceof Error ? e.message : String(e))); throw e; }
          }}
        />
        <label className="hint" style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
          <input type="checkbox" checked={useTemplate} onChange={e => setUseTemplate(e.target.checked)} />
          用 H3 六段式模板编译（手动改写后以你的文本为准）
        </label>

        {(mode === 'auto' || mode === 'fl2va') && shotRefsMode && <div className="hint" style={{ marginBottom: 8, color: '#a99bff' }}>📌 {shotRefsMode}</div>}
        {mode === 'fl2va' && <p className="hint" style={{ marginBottom: 8 }}>首尾帧图请在「分镜编辑器 → 镜头参考图」中把对应图片的角色设为「首帧」或「尾帧」，提交时会通过 tela 的 first_frame / last_frame 参数严格锁定画面第一帧与最后一帧。</p>}
        {(mode === 'ref2va' || (mode === 'auto' && refsText.trim())) && <>
          <div className="hint">默认使用「分镜编辑器 → 镜头参考图」里的参考图（最多取前 3 张）。在下面填写路径时会改用手动路径：</div>
          <label className="field">手动参考图路径（可选覆盖；每行一张，png/jpg/jpeg/webp，最多 3 张；自动追加 :0.92mp 缩放）
            <textarea value={refsText} onChange={e => { setRefsText(e.target.value); }} rows={2} placeholder="留空则自动使用分镜编辑器里挂的参考图；例如 D:/图片/主角参考.png" aria-label="参考图路径" />
          </label>
        </>}

        <div className="grid two">
          <label className="field">画面尺寸（选择即生效，直接决定提交的分辨率）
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
            {customSizeMode && <input aria-label="自定义尺寸" style={{ marginTop: 4 }} value={overrideSize} onChange={e => setOverrideSize(e.target.value)} placeholder="如 832x1472（32 的倍数）" />}
            {customSizeMode && overrideSize && <SizeHint value={overrideSize} />}
          </label>
          <label className="field">覆盖帧数（留空按镜头时长换算 17k+5 @24fps；实测下限 73 帧）
            <input type="number" value={overrideFrames} onChange={e => setOverrideFrames(e.target.value)} placeholder="如 73 / 124" />
          </label>
          <label className="field">覆盖种子 seed（留空随机）
            <input type="number" value={overrideSeed} onChange={e => setOverrideSeed(e.target.value)} placeholder="随机" />
          </label>
          <label className="field">音频
            <select value={audio} onChange={e => setAudio(e.target.value)}>
              <option value="generate">generate · 生成同步音频/语音</option>
              <option value="none">none · 静音</option>
            </select>
          </label>
        </div>

        <div className="row" style={{ marginTop: 8, marginBottom: 2 }}>
          <button className="primary" disabled={busy} onClick={() => void submit()}>{busy ? '提交中…' : '▶ 提交到 tela 生成（本地）'}</button>
          {status?.online === false && <span className="hint">服务离线时提交会自动后台拉起 tela serve</span>}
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
        <div className="hint" style={{ fontSize: 11, opacity: 0.8 }}>{j.created_at ? new Date(j.created_at).toLocaleString() : ''} · 任务 {j.id.slice(0, 8)}{j.remote_video_id ? ' · 远端 ' + j.remote_video_id.slice(0, 14) : ''}</div>
        <details style={{ marginTop: 4 }}>
          <summary className="hint" style={{ cursor: 'pointer', fontSize: 12 }}>查看提交的完整提示词</summary>
          <pre className="output" style={{ maxHeight: 160, fontSize: 12, whiteSpace: 'pre-wrap' }}>{j.compiled_prompt_text}</pre>
        </details>
        {j.error_message && <div style={{ color: j.status === 'cancelled' ? '#ffd08a' : '#ff9b9b', fontSize: 12, marginTop: 6 }}>{j.error_message}</div>}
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
