import React, { useCallback, useEffect, useState } from 'react';
import type { ApiFn } from './api';
import type { Project, Shot } from './types';

type PlanItem = {
  index: number; shot_id: string; caption: string; duration_ms: number; start_ms: number;
  video: VideoVersion | null; video_versions: VideoVersion[]; stale?: boolean;
};
type VideoVersion = { job_id: string; filename: string; source: 'tela' | 'comfyui'; path: string; created_at: number; stale?: boolean; download_url?: string };
type Plan = { stale_count?: number; shot_count: number; ready_count: number; missing_shot_labels: string[]; total_duration_ms: number; items: PlanItem[] };
type RenderTask = {
  task_id: string; status: 'queued' | 'running' | 'succeeded' | 'failed'; progress: number; stage: string;
  error_message?: string; download_url?: string; duration_seconds?: number; file_size_mb?: number; skipped_shots?: string[]; render_kind?: 'preview' | 'final';
};
type TimelineEdit = { shot_id: string; duration_ms: number; trim_start_ms: number; transition_ms: number; video_job_id?: string; video_filename?: string };

function videoPreviewUrl(video: VideoVersion): string {
  const engine = video.source === 'tela' ? 'tela' : 'comfyui';
  return video.download_url || `/api/v1/${engine}/jobs/${encodeURIComponent(video.job_id)}/files/${encodeURIComponent(video.filename)}`;
}

export function MvRenderPanel({ api, project, shots, onNotice }: {
  api: ApiFn; project: Project | null; shots: Shot[]; onNotice: (msg: string) => void;
}) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [task, setTask] = useState<RenderTask | null>(null);
  const [taskKind, setTaskKind] = useState<'preview' | 'final'>('final');
  const [busy, setBusy] = useState(false);
  const [useScore, setUseScore] = useState(true);
  const [subtitles, setSubtitles] = useState(true);
  const [timeline, setTimeline] = useState<TimelineEdit[]>([]);

  const refreshPlan = useCallback(async () => {
    if (!project) { setPlan(null); return; }
    try {
      const p = await api<Plan>(`/projects/${project.id}/mv/plan`);
      setPlan(p);
      setTimeline(old => {
        const saved = (() => { try { return JSON.parse(localStorage.getItem(`cinepilot_timeline:${project.id}`) || '[]') as TimelineEdit[]; } catch { return []; } })();
        const source = old.length ? old : saved;
        const byId = new Map(p.items.map(it => [it.shot_id, it]));
        const ordered = source.flatMap(x => byId.has(x.shot_id) ? [byId.get(x.shot_id)!] : []);
        const included = new Set(ordered.map(it => it.shot_id));
        return [...ordered, ...p.items.filter(it => !included.has(it.shot_id))].map(it => {
          const existing = source.find(x => x.shot_id === it.shot_id);
          const stillAvailable = existing?.video_job_id && it.video_versions.some(v => v.job_id === existing.video_job_id && v.filename === existing.video_filename);
          return existing ? { ...existing, video_job_id: stillAvailable ? existing.video_job_id : undefined, video_filename: stillAvailable ? existing.video_filename : undefined } : { shot_id: it.shot_id, duration_ms: it.duration_ms, trim_start_ms: 0, transition_ms: 350 };
        });
      });
    } catch { /* ignore */ }
  }, [api, project?.id]);

  const saveTimeline = (next: TimelineEdit[]) => {
    setTimeline(next);
    if (project) try { localStorage.setItem(`cinepilot_timeline:${project.id}`, JSON.stringify(next)); } catch { /* local storage unavailable */ }
  };
  const moveTimeline = (shotId: string, delta: number) => {
    const at = timeline.findIndex(x => x.shot_id === shotId), to = at + delta;
    if (at < 0 || to < 0 || to >= timeline.length) return;
    const next = [...timeline]; [next[at], next[to]] = [next[to], next[at]]; saveTimeline(next);
  };

  useEffect(() => {
    void refreshPlan();
    const t = setInterval(() => { void refreshPlan(); }, 6000);
    return () => clearInterval(t);
  }, [refreshPlan]);

  useEffect(() => {
    if (!task || (task.status !== 'queued' && task.status !== 'running')) return;
    const timer = setInterval(async () => {
      try {
        const cur = await api<RenderTask>(`/mv/renders/${task.task_id}`);
        setTask(cur);
        if (cur.status === 'succeeded') onNotice(`${taskKind === 'preview' ? '低清预览' : 'MV 成片'}合成完成！时长 ${cur.duration_seconds ?? '?'} 秒，文件大小 ${cur.file_size_mb ?? '?'} MB`);
        if (cur.status === 'failed') onNotice(`${taskKind === 'preview' ? '低清预览' : 'MV'}合成失败：` + (cur.error_message || '未知原因'));
      } catch { /* ignore */ }
    }, 2500);
    return () => clearInterval(timer);
  }, [task?.task_id, task?.status, taskKind, api, onNotice]);

  const startRender = async (preview = false) => {
    if (!project) { onNotice('请先选择项目'); return; }
    if (!plan || plan.ready_count === 0) { onNotice('还没有已生成的镜头视频，请先在「本地 tela H3」或「本地 ComfyUI」页面生成镜头'); return; }
    if (plan.missing_shot_labels.length > 0) {
      onNotice(`注意：还有 ${plan.missing_shot_labels.length} 个镜头未生成视频（${plan.missing_shot_labels.join('、')}），本次先合成已就绪的 ${plan.ready_count} 个镜头。`);
    }
    setBusy(true);
    try {
      const t = await api<RenderTask>(`/projects/${project.id}/mv/render`, {
        method: 'POST',
        body: JSON.stringify({ width: preview ? 640 : 1280, height: preview ? 360 : 720, burn_subtitles: preview ? false : subtitles, use_score: preview ? false : useScore, timeline }),
      });
      setTaskKind(preview ? 'preview' : 'final');
      setTask({ ...t, render_kind: preview ? 'preview' : 'final' });
      onNotice(preview ? '低清粗剪预览已开始（640×360，无配乐与字幕）' : 'MV 视频合成已开始，将在本地完成拼接、转场、配乐与字幕');
    } catch (e) { onNotice('启动合成失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  return <section className="panel" style={{ marginBottom: 16 }}>
    <div className="row space">
      <h2 style={{ marginBottom: 6 }}>🎬 本地 MV 成片合成（视频片段拼接 + 配乐 + 意境字幕）</h2>
      {plan && <span className="tag">{plan.ready_count} / {plan.shot_count} 个镜头素材已就绪</span>}
    </div>
    <p className="hint">自动收集每个镜头在「本地 tela H3」或「本地 ComfyUI」已生成完成的视频，本地 ffmpeg 统一画幅、添加淡入淡出叠化、意境字幕，并合成五声音阶草原风背景乐。全程本机处理、零云端扣费。</p>
    {plan && plan.items.length > 0 && <div className="grid two" style={{ marginTop: 12, marginBottom: 12 }}>
      {timeline.map((edit, order) => { const it = plan.items.find(x => x.shot_id === edit.shot_id)!; const selectedVideo = it.video_versions.find(v => v.job_id === edit.video_job_id && v.filename === edit.video_filename) || it.video; return <div key={it.shot_id} className="assetCard" style={{ border: selectedVideo ? '1px solid rgba(46,139,87,.45)' : '1px solid rgba(217,119,6,.45)' }}>
        <div className="row space">
          <strong>剪辑位 {String(order + 1).padStart(3, '0')} · S{String(it.index + 1).padStart(3, '0')}</strong>
          <span><button type="button" disabled={order === 0} onClick={() => moveTimeline(it.shot_id, -1)}>↑</button> <button type="button" disabled={order === timeline.length - 1} onClick={() => moveTimeline(it.shot_id, 1)}>↓</button></span>
          <span className="tag" style={selectedVideo ? undefined : { background: 'rgba(217,119,6,.2)', color: '#e0a43a' }}>{selectedVideo?.stale ? '⚠ 素材需复核' : selectedVideo ? `已就绪（${selectedVideo.source === 'tela' ? 'tela H3' : 'ComfyUI'}）` : '待生成视频'}</span>
        </div>
        {selectedVideo ? <video key={videoPreviewUrl(selectedVideo)} aria-label={`S${String(it.index + 1).padStart(3, '0')} 视频预览`}
          className="editClipPreview" src={videoPreviewUrl(selectedVideo)} controls playsInline preload="metadata" />
          : <p style={{ margin: '6px 0 2px', color: 'var(--text-body)' }}>{it.caption || '该镜头尚未生成视频'}</p>}
        <div className="row" style={{ flexWrap: 'wrap', marginTop: 8 }}>
          <label className="hint">片段时长 <input aria-label={`S${it.index + 1}片段时长`} type="number" min="0.5" step="0.5" value={(edit.duration_ms / 1000).toFixed(1)} style={{ width: 72 }} onChange={e => saveTimeline(timeline.map(x => x.shot_id === it.shot_id ? { ...x, duration_ms: Math.max(500, Number(e.target.value) * 1000 || 500) } : x))} /> 秒</label>
          <label className="hint">入点 <input aria-label={`S${it.index + 1}入点`} type="number" min="0" step="0.5" value={(edit.trim_start_ms / 1000).toFixed(1)} style={{ width: 72 }} onChange={e => saveTimeline(timeline.map(x => x.shot_id === it.shot_id ? { ...x, trim_start_ms: Math.max(0, Number(e.target.value) * 1000 || 0) } : x))} /> 秒</label>
          <label className="hint">转场 <input aria-label={`S${it.index + 1}转场`} type="number" min="0" max="1.5" step="0.1" value={(edit.transition_ms / 1000).toFixed(1)} style={{ width: 62 }} onChange={e => saveTimeline(timeline.map(x => x.shot_id === it.shot_id ? { ...x, transition_ms: Math.max(0, Math.min(1500, Number(e.target.value) * 1000 || 0)) } : x))} /> 秒</label>
        </div>
        {it.video_versions.length > 1 && <label className="hint" style={{ display: 'block', marginTop: 8 }}>成片版本<select aria-label={`S${it.index + 1}成片版本`} value={edit.video_job_id ? `${edit.video_job_id}::${edit.video_filename}` : ''} onChange={e => { const [video_job_id, ...filename] = e.target.value.split('::'); saveTimeline(timeline.map(x => x.shot_id === it.shot_id ? { ...x, video_job_id: video_job_id || undefined, video_filename: video_job_id ? filename.join('::') : undefined } : x)); }}><option value="">分镜采用版本（默认）</option>{it.video_versions.map((v, vi) => <option key={`${v.job_id}-${v.filename}`} value={`${v.job_id}::${v.filename}`}>版本 {it.video_versions.length - vi} · {v.source === 'tela' ? 'tela' : 'ComfyUI'} · {v.filename}{v.stale ? '（旧提示词）' : ''}</option>)}</select></label>}
        <span className="hint">{selectedVideo ? `文件：${selectedVideo.filename}` : '该镜头缺少素材'}</span>
      </div>; })}
    </div>}
    <div className="row" style={{ marginBottom: 10 }}>
      <label className="row" style={{ gap: 6, fontSize: 'calc(13px * var(--font-scale))' }}><input type="checkbox" checked={subtitles} onChange={e => setSubtitles(e.target.checked)} /> 烧录意境字幕</label>
      <label className="row" style={{ gap: 6, fontSize: 'calc(13px * var(--font-scale))' }}><input type="checkbox" checked={useScore} onChange={e => setUseScore(e.target.checked)} /> 叠加原创草原风纯音乐</label>
    </div>
    <div className="row">
      <button onClick={() => { if (project) { localStorage.removeItem(`cinepilot_timeline:${project.id}`); setTimeline(plan?.items.map(it => ({ shot_id: it.shot_id, duration_ms: it.duration_ms, trim_start_ms: 0, transition_ms: 350 })) || []); } }}>恢复默认时间线</button>
      <button onClick={() => project && window.open(`/api/v1/projects/${project.id}/mv/handoff?timeline=${encodeURIComponent(JSON.stringify(timeline))}`, '_blank')}>⇩ 下载剪辑交接包</button>
      <button disabled={!project || !plan || plan.ready_count === 0 || busy || task?.status === 'running' || task?.status === 'queued'} onClick={() => void startRender(true)}>低清粗剪预览（640×360）</button>
      <button className="primary" disabled={!project || !plan || plan.ready_count === 0 || busy || task?.status === 'running' || task?.status === 'queued'} onClick={() => void startRender(false)}>
        {task?.status === 'running' || task?.status === 'queued' ? `正在合成… ${task.progress}%（${task.stage}）` : '🎬 合成完整 MV 视频（1280×720 MP4）'}
      </button>
      <button onClick={() => void refreshPlan()}>刷新素材状态</button>
    </div>
    {task && task.status === 'failed' && <p className="dangerText" style={{ marginTop: 10 }}>合成失败：{task.error_message}</p>}
    {task?.status === 'succeeded' && task.download_url && <div style={{ marginTop: 16 }}>
      <h2>{taskKind === 'preview' ? '最新低清粗剪预览' : '最新合成 MV 成片'}</h2>
      <video src={task.download_url} controls style={{ width: '100%', maxWidth: 860, borderRadius: 10, background: '#000' }} />
      <p className="hint" style={{ marginTop: 8 }}>已保存到本地 <code>backend/data/mv_renders/{project?.id}/</code> 目录（时长约 {task.duration_seconds}s，大小 {task.file_size_mb} MB）。{taskKind === 'preview' ? '此预览为 640×360，不包含配乐和字幕。' : ''}</p>
    </div>}
  </section>;
}
