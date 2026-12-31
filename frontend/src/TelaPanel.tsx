import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import type { Shot, Project } from './types';
import { useGpuConfirm } from './gpuConfirm';
import { GpuStatusBar } from './GpuStatusBar';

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
type PreflightCheck = { key: string; label: string; ok: boolean; detail: string };
type PreflightResult = {
  ok: boolean; summary: string; checks: PreflightCheck[]; warnings: string[];
  request_preview: Record<string, unknown>; compiled_prompt_text: string; computed_frames: number | null; mode: string | null;
};

const STATUS_TEXT: Record<string, string> = {
  queued: '排队中', running: '生成中', succeeded: '已完成', failed: '失败', cancelled: '已取消',
};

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

const SIZE_OPTIONS = [
  { value: '640x352', label: '640×352 · 快速试跑档（约 40 秒，推荐先测）' },
  { value: '736x416', label: '736×416 · 横屏轻量档' },
  { value: '960x544', label: '960×544 · 横屏均衡档（16:9，32 的倍数）' },
  { value: '1280x704', label: '1280×704 · 横屏高清档（16:9，32 的倍数）' },
  { value: '1312x736', label: '1312×736 · 横屏原生高质档（约 105 秒）' },
  { value: '736x1312', label: '736×1312 · 竖屏 9:16 原生高质档' },
];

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
  useEffect(() => { try { localStorage.setItem('cinepilot_tela_size', overrideSize); } catch { /* ignore */ } }, [overrideSize]);
  const [overrideFrames, setOverrideFrames] = useState('');
  const [overrideSeed, setOverrideSeed] = useState('');
  const [audio, setAudio] = useState('generate');
  const [preflight, setPreflight] = useState<PreflightResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [preflightBusy, setPreflightBusy] = useState(false);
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
    if (promptDirty && promptText.trim()) o.prompt = promptText.trim();
    if (mode === 'ref2va') {
      const refs = refsText.split(/[\r\n,;]+/).map(s => s.trim()).filter(Boolean);
      if (refs.length) o.refs = refs;
    }
    if (overrideSize.trim()) o.size = overrideSize.trim();
    if (overrideFrames.trim()) o.frames = Number(overrideFrames);
    if (overrideSeed.trim()) o.seed = Number(overrideSeed);
    return o;
  };

  const runPreflight = async () => {
    if (!selectedShotId) { onNotice('请先选择一个镜头'); return; }
    setPreflightBusy(true);
    try {
      const r = await api<PreflightResult>('/tela/preflight', {
        method: 'POST', body: JSON.stringify({ shot_id: selectedShotId, overrides: buildOverrides(), tela_base_url: baseUrl }),
      });
      setPreflight(r);
      onNotice(r.summary);
    } catch (e) {
      setPreflight(null);
      onNotice('预检失败：' + (e instanceof Error ? e.message : String(e)));
    } finally { setPreflightBusy(false); }
  };

  const submit = async () => {
    if (!selectedShotId) { onNotice('请先选择目标镜头'); return; }
    const shot = currentShot;
    const label = shot ? `「${shot.action.slice(0, 24)}」` : selectedShotId;
    const msg = `即将把镜头 ${label} 提交到本地 tela（MiniMax-H3，${baseUrl}）生成，会占用本机 GPU 约 2 分钟（3 秒 0.92MP）。\n` +
      (status?.online ? '' : '\n服务当前未启动：提交时会自动在后台拉起 tela serve（无窗口、懒加载权重）。\n') +
      (preflight && !preflight.ok ? `\n⚠️ 上次预检未通过（${preflight.summary}），提交可能失败。\n` : '') +
      '\n确认提交生成吗？';
    const okConfirm = isTestMode ? confirmFn(msg) : await gpuConfirm.askGpuConfirm(msg, true);
    if (!okConfirm) return;
    setBusy(true);
    try {
      await api('/tela/jobs', {
        method: 'POST',
        body: JSON.stringify({ shot_id: selectedShotId, overrides: buildOverrides(), confirm_local_gpu: true, tela_base_url: baseUrl }),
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

  return <div>
    {gpuConfirm.modal}
    <GpuStatusBar api={api} onNotice={onNotice} />
    {gpuConfirm.skipped && <div className="hint" style={{ marginBottom: 8 }}>已开启「提交本地视频不再提醒」<button type="button" style={{ marginLeft: 8 }} onClick={gpuConfirm.restoreReminders}>恢复提醒</button></div>}
    <div className="panel" style={{ marginBottom: 14 }}>
      <div className="row space">
        <div>
          <h2 style={{ marginBottom: 6 }}>🎞️ 本地 tela · MiniMax-H3 服务状态</h2>
          <div className="hint">sfumato-ai/tela 0.5.26 + MiniMax-H3 INT4 + AnyFlow2 4 步 LoRA。默认地址 127.0.0.1:8765；按需启动、无窗口、首个任务才懒加载权重，闲置 15 分钟自动卸载显存。</div>
        </div>
        <div className="row">
          {status?.online && <span className="tag" style={{ background: status.source === 'cinepilot_managed' ? '#245a8a' : '#3b5e37' }}>
            {status.source === 'cinepilot_managed' ? `CinePilot 后台进程 (PID ${status.managed_pid})` : '外部已运行的 tela 服务'}
          </span>}
          <span className="tag" style={{ background: status?.online ? '#1f6e4a' : '#6e3a3a' }}>{status?.online ? '● 在线' : '○ 离线'}</span>
        </div>
      </div>
      <div className="row" style={{ marginTop: 10 }}>
        <input style={{ maxWidth: 300 }} value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:8765" aria-label="tela 服务地址" />
        <button onClick={() => void refreshAll()}>刷新状态 / 健康检查</button>
        {!status?.online && <button className="primary" disabled={starting} onClick={() => void startServer()}>{starting ? '后台启动中…' : '▶ 后台启动 tela serve（无窗口）'}</button>}
        {status?.online && status.source === 'cinepilot_managed' && <button disabled={stopping} onClick={() => void stopServer()}>{stopping ? '停止中…' : '■ 停止后台 tela serve'}</button>}
        {status?.source === 'cinepilot_managed' && <button onClick={() => void toggleLogs()}>{showLogs ? '收起后台日志' : '查看后台日志'}</button>}
      </div>
      {status?.online && <div className="row" style={{ marginTop: 10, flexWrap: 'wrap' }}>
        <span className="tag">v{status.version || '?'}</span>
        <span className="tag">GPU：{status.gpu || '未知'}</span>
        <span className="tag" style={{ background: status.vram_loaded ? '#245a8a' : '#3b5e37' }}>{status.vram_loaded ? `权重已加载（显存剩 ${status.vram_free_mb ?? '?'} MB）` : '权重未加载（懒加载）'}</span>
        <span className="tag">队列 进行中 {status.jobs_in_progress ?? 0} / 排队 {status.jobs_queued ?? 0}</span>
        <span className="tag">已生成 {status.renders ?? 0}</span>
        {status.models && status.models.length > 0 && <span className="hint">可用底模：{status.models.join('、')}</span>}
      </div>}
      {status && !status.online && <p className="hint" style={{ color: '#e0a43a', marginTop: 8 }}>{status.message}</p>}
      {status?.paths && (!status.paths.tela_exe_found || !status.paths.models_dir_found) && <p className="hint" style={{ color: '#d64545', marginTop: 6 }}>
        诊断：tela.exe {status.paths.tela_exe_found ? '已找到' : '未找到'}（{status.paths.tela_exe || '请设置 TELA_EXE_PATH'}）；模型目录 {status.paths.models_dir_found ? '正常' : '不存在'}（{status.paths.models_dir}）
      </p>}
      {showLogs && <pre className="logBox">{logs.join('\n') || '暂无后台日志'}</pre>}
    </div>

    <section className="panel" style={{ marginBottom: 14 }}>
      <h2>① 选择镜头与生成参数</h2>
      {!project || !shots.length ? <p className="hint">请先在「项目中心」打开一个含镜头的项目（当前可选镜头数：{shots.length}）。</p> : <>
        <div className="grid two">
          <label className="field">生成模式
            <select value={mode} onChange={e => { setMode(e.target.value as 'auto' | 't2va' | 'fl2va' | 'ref2va'); setPreflight(null); }}>
              <option value="auto">自动（按分镜编辑器的镜头参考图自动匹配：有首尾帧走 FL2VA，有参考图走 Ref2VA，无图走文生）</option>
              <option value="fl2va">首尾帧模式 FL2VA（严格锁定画面首帧和尾帧，用分镜编辑器里标的首帧/尾帧）</option>
              <option value="ref2va">参考图模式 Ref2VA（参考图仅作人物/风格参考，不锁定具体首尾帧）</option>
              <option value="t2va">文生视频 T2VA（纯文字生成，不使用镜头参考图）</option>
            </select>
          </label>
          <label className="field">目标镜头
            <select value={selectedShotId} onChange={e => { setSelectedShotId(e.target.value); setPromptDirty(false); setPreflight(null); }}>
              {shots.map((s, i) => <option key={s.id} value={s.id}>S{String(i + 1).padStart(3, '0')}：{s.action.slice(0, 40)}（{s.duration_ms / 1000}s）</option>)}
            </select>
          </label>
        </div>

        <label className="field">提示词（不修改时由后端自动编译：镜头英文视觉提示 + 角色/场景卡英文设定，可点「预检」查看完整提示词；手动修改后按你的文本提交）
          <textarea value={promptText} onChange={e => { setPromptText(e.target.value); setPromptDirty(true); }} rows={3} />
        </label>
        <label className="hint" style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
          <input type="checkbox" checked={useTemplate} onChange={e => setUseTemplate(e.target.checked)} />
          用 MiniMax-H3 官方六段式模板编译（subject_definitions / summary / retention_analysis / detailed_description / overall_soundscape / non_diegetic_music；手动改写提示词时仍以你的文本为准）
        </label>

        {(mode === 'auto' || mode === 'fl2va') && shotRefsMode && <div className="hint" style={{ marginBottom: 8, color: '#a99bff' }}>📌 {shotRefsMode}</div>}
        {mode === 'fl2va' && <p className="hint" style={{ marginBottom: 8 }}>首尾帧图请在「分镜编辑器 → 镜头参考图」中把对应图片的角色设为「首帧」或「尾帧」，提交时会通过 tela 的 first_frame / last_frame 参数严格锁定画面第一帧与最后一帧。</p>}
        {(mode === 'ref2va' || (mode === 'auto' && refsText.trim())) && <>
          <div className="hint">默认使用「分镜编辑器 → 镜头参考图」里的参考图（最多取前 3 张）。在下面填写路径时会改用手动路径：</div>
          <label className="field">手动参考图路径（可选覆盖；每行一张，png/jpg/jpeg/webp，最多 3 张；自动追加 :0.92mp 缩放）
            <textarea value={refsText} onChange={e => { setRefsText(e.target.value); setPreflight(null); }} rows={2} placeholder="留空则自动使用分镜编辑器里挂的参考图；例如 D:/图片/主角参考.png" aria-label="参考图路径" />
          </label>
        </>}

        <div className="grid two">
          <label className="field">画面尺寸（选择即生效，直接决定提交的分辨率）
            <select aria-label="画面尺寸档位" value={SIZE_OPTIONS.some(o => o.value === overrideSize) ? overrideSize : (overrideSize ? '__custom' : '')} onChange={e => {
              const v = e.target.value;
              setOverrideSize(v === '__custom' ? (overrideSize || '640x352') : v);
              setPreflight(null);
            }}>
              <option value="">默认按项目画幅（16:9 → 1312×736，9:16 → 736×1312）</option>
              {SIZE_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
              <option value="__custom">自定义尺寸（宽×高，须为 32 的倍数）…</option>
            </select>
            {overrideSize && !SIZE_OPTIONS.some(o => o.value === overrideSize) && <input aria-label="自定义尺寸" style={{ marginTop: 6 }} value={overrideSize} onChange={e => setOverrideSize(e.target.value)} placeholder="如 640x352（32 的倍数）" />}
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

        <div className="row" style={{ marginTop: 6 }}>
          <button disabled={preflightBusy} onClick={() => void runPreflight()}>{preflightBusy ? '预检中…' : '🔍 运行前预检（不占 GPU）'}</button>
          <button className="primary" disabled={busy} onClick={() => void submit()}>{busy ? '提交中…' : '▶ 提交到 tela 生成（本地）'}</button>
          {status?.online === false && <span className="hint">服务离线时提交会自动后台拉起 tela serve</span>}
        </div>

        {preflight && <div className="panel" style={{ marginTop: 10, borderColor: preflight.ok ? '#2e8b57' : '#d97706', background: preflight.ok ? 'rgba(46, 139, 87, 0.12)' : 'rgba(217, 119, 6, 0.12)' }}>
          <strong style={{ color: preflight.ok ? '#7ce8a8' : '#ffd08a' }}>{preflight.ok ? '✅ 预检通过' : '⚠️ 预检发现问题'}</strong>
          <p style={{ fontSize: 13, margin: '6px 0' }}>{preflight.summary}</p>
          <ul style={{ fontSize: 12, margin: '4px 0', paddingLeft: 18 }}>
            {preflight.checks.map(c => <li key={c.key} style={{ color: c.ok ? '#b9e8c9' : '#ffb4b4' }}>{c.ok ? '✓' : '✗'} {c.label}：{c.detail}</li>)}
          </ul>
          {preflight.warnings.length > 0 && <ul style={{ fontSize: 12, margin: '4px 0', paddingLeft: 18, color: '#e0a43a' }}>
            {preflight.warnings.map((w, i) => <li key={i}>{w}</li>)}
          </ul>}
          {preflight.compiled_prompt_text && <details style={{ marginTop: 6 }}>
            <summary className="hint" style={{ cursor: 'pointer' }}>查看将提交的完整提示词（{preflight.compiled_prompt_text.length} 字符）</summary>
            <pre className="output" style={{ maxHeight: 220, whiteSpace: 'pre-wrap' }}>{preflight.compiled_prompt_text}</pre>
          </details>}
          {preflight.request_preview && Object.keys(preflight.request_preview).length > 0 && <div className="hint" style={{ marginTop: 4 }}>请求预览：{JSON.stringify(preflight.request_preview)}</div>}
        </div>}
      </>}
    </section>

    <section className="panel">
      <div className="row space"><h2>② 本地 tela 生成记录（每 4 秒自动刷新进度）</h2><button onClick={() => void refreshAll()}>手动刷新</button></div>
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
