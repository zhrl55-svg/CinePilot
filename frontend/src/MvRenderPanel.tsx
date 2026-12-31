import React, { useCallback, useEffect, useState } from 'react';
import type { ApiFn } from './api';
import type { Project, Shot } from './types';

type PlanItem = {
  index: number; shot_id: string; caption: string; duration_ms: number; start_ms: number;
  video: { filename: string; source: 'tela' | 'comfyui'; path: string } | null; stale?: boolean;
};
type Plan = { stale_count?: number; shot_count: number; ready_count: number; missing_shot_labels: string[]; total_duration_ms: number; items: PlanItem[] };
type RenderTask = {
  task_id: string; status: 'queued' | 'running' | 'succeeded' | 'failed'; progress: number; stage: string;
  error_message?: string; download_url?: string; duration_seconds?: number; file_size_mb?: number; skipped_shots?: string[];
};

export function MvRenderPanel({ api, project, shots, onNotice }: {
  api: ApiFn; project: Project | null; shots: Shot[]; onNotice: (msg: string) => void;
}) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [task, setTask] = useState<RenderTask | null>(null);
  const [busy, setBusy] = useState(false);
  const [useScore, setUseScore] = useState(true);
  const [subtitles, setSubtitles] = useState(true);

  const refreshPlan = useCallback(async () => {
    if (!project) { setPlan(null); return; }
    try {
      const p = await api<Plan>(`/projects/${project.id}/mv/plan`);
      setPlan(p);
    } catch { /* ignore */ }
  }, [api, project?.id]);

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
        if (cur.status === 'succeeded') onNotice(`MV 合成完成！时长 ${cur.duration_seconds ?? '?'} 秒，文件大小 ${cur.file_size_mb ?? '?'} MB`);
        if (cur.status === 'failed') onNotice('MV 合成失败：' + (cur.error_message || '未知原因'));
      } catch { /* ignore */ }
    }, 2500);
    return () => clearInterval(timer);
  }, [task?.task_id, task?.status, api, onNotice]);

  const startRender = async () => {
    if (!project) { onNotice('请先选择项目'); return; }
    if (!plan || plan.ready_count === 0) { onNotice('还没有已生成的镜头视频，请先在「本地 tela H3」或「本地 ComfyUI」页面生成镜头'); return; }
    if (plan.missing_shot_labels.length > 0) {
      onNotice(`注意：还有 ${plan.missing_shot_labels.length} 个镜头未生成视频（${plan.missing_shot_labels.join('、')}），本次先合成已就绪的 ${plan.ready_count} 个镜头。`);
    }
    setBusy(true);
    try {
      const t = await api<RenderTask>(`/projects/${project.id}/mv/render`, {
        method: 'POST',
        body: JSON.stringify({ width: 1280, height: 720, burn_subtitles: subtitles, use_score: useScore }),
      });
      setTask(t);
      onNotice('MV 视频合成已开始，将在本地完成拼接、转场、配乐与字幕');
    } catch (e) { onNotice('启动合成失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  return <section className="panel" style={{ marginBottom: 16 }}>
    <div className="row space">
      <h2 style={{ marginBottom: 6 }}>🎬 本地 MV 成片合成（视频片段拼接 + 配乐 + 意境字幕）</h2>
      {plan && <span className="tag">{plan.ready_count} / {plan.shot_count} 个镜头素材已就绪</span>}
    </div>
    <p className="hint">自动收集每个镜头在「本地 tela H3」或「本地 ComfyUI」已生成完成的视频，本地 ffmpeg 统一画幅、添加淡入淡出叠化、意境字幕，并合成五声音阶草原风背景乐。全程本机处理、零云端扣费。</p>
    {plan && plan.items.length > 0 && <div className="grid two" style={{ marginTop: 12, marginBottom: 12 }}>
      {plan.items.map(it => <div key={it.shot_id} className="assetCard" style={{ border: it.video ? '1px solid rgba(46,139,87,.45)' : '1px solid rgba(217,119,6,.45)' }}>
        <div className="row space">
          <strong>S{String(it.index + 1).padStart(3, '0')}</strong>
          <span className="tag" style={it.video ? undefined : { background: 'rgba(217,119,6,.2)', color: '#e0a43a' }}>{it.stale ? '⚠ 提示词已改，素材为旧版' : it.video ? `已就绪（${it.video.source === 'tela' ? 'tela H3' : 'ComfyUI'}）` : '待生成视频'}</span>
        </div>
        <p style={{ margin: '6px 0 2px', color: 'var(--text-body)' }}>{it.caption}</p>
        <span className="hint">时长 {it.duration_ms / 1000}s{it.video ? ` · 文件：${it.video.filename}` : ''}</span>
      </div>)}
    </div>}
    <div className="row" style={{ marginBottom: 10 }}>
      <label className="row" style={{ gap: 6, fontSize: 'calc(13px * var(--font-scale))' }}><input type="checkbox" checked={subtitles} onChange={e => setSubtitles(e.target.checked)} /> 烧录意境字幕</label>
      <label className="row" style={{ gap: 6, fontSize: 'calc(13px * var(--font-scale))' }}><input type="checkbox" checked={useScore} onChange={e => setUseScore(e.target.checked)} /> 叠加原创草原风纯音乐</label>
    </div>
    <div className="row">
      <button className="primary" disabled={!project || !plan || plan.ready_count === 0 || busy || task?.status === 'running' || task?.status === 'queued'} onClick={() => void startRender()}>
        {task?.status === 'running' || task?.status === 'queued' ? `正在合成… ${task.progress}%（${task.stage}）` : '🎬 合成完整 MV 视频（1280×720 MP4）'}
      </button>
      <button onClick={() => void refreshPlan()}>刷新素材状态</button>
    </div>
    {task && task.status === 'failed' && <p className="dangerText" style={{ marginTop: 10 }}>合成失败：{task.error_message}</p>}
    {task?.status === 'succeeded' && task.download_url && <div style={{ marginTop: 16 }}>
      <h2>最新合成 MV 成片</h2>
      <video src={task.download_url} controls style={{ width: '100%', maxWidth: 860, borderRadius: 10, background: '#000' }} />
      <p className="hint" style={{ marginTop: 8 }}>已保存到本地 <code>backend/data/mv_renders/{project?.id}/</code> 目录（时长约 {task.duration_seconds}s，大小 {task.file_size_mb} MB）。</p>
    </div>}
  </section>;
}
