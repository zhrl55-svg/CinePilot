import { shotDisplayName } from './shotDisplayName';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createApi } from './api';
import type { ApiFn } from './api';
import { ComfyPanel } from './ComfyPanel';
import { TelaPanel } from './TelaPanel';
import { MvRenderPanel } from './MvRenderPanel';
import { ShotVideoVersions, videoKey } from './ShotVideoVersions';
import type { ShotMedia, ShotVideo } from './ShotVideoVersions';
import { LlmSettingsPanel } from './LlmSettingsPanel';
import { AssetsBiblePanel } from './AssetsBiblePanel';
import { PropsPanel } from './PropsPanel';
import { ScriptWriterPanel, ScriptOptimizeBar } from './ScriptWriterPanel';
import type { Project, Shot, Character, Scene, Prop, ModelVersion, CompiledItem, Issue, Page, Evidence, JobInfo, ShotRevisionItem, AssetSummary, ShotReferenceImage } from './types';
import { ShotReferencePanel, REF_DRAG_MIME, getActiveRefDrag } from './ShotReferencePanel';
import { SupportServicesPanel } from './SupportServicesPanel';
import { LocalEnginesSettingsPanel } from './LocalEnginesSettingsPanel';

function assetNoticeText(a?: AssetSummary): string {
  if (!a) return '';
  const parts: string[] = [];
  if (a.created_characters.length) parts.push(`新建角色卡：${a.created_characters.join('、')}`);
  if (a.created_scenes.length) parts.push(`新建场景卡：${a.created_scenes.join('、')}`);
  if (a.created_props?.length) parts.push(`新建道具卡：${a.created_props.join('、')}`);
  const reused = a.reused_characters.length + a.reused_scenes.length + (a.reused_props?.length || 0);
  if (reused) parts.push(`复用已有卡 ${reused} 张`);
  return parts.length ? `；${parts.join('；')}` : '';
}

const PAGES: { key: Page; label: string; icon: string }[] = [
  { key: 'projects', label: '项目中心', icon: '▦' },
  { key: 'script', label: 'AI 导演 / 剧本', icon: '✦' },
  { key: 'storyboard', label: '分镜编辑器', icon: '▤' },
  { key: 'models', label: '模型适配', icon: '◈' },
  { key: 'comfyui', label: '本地 ComfyUI', icon: '🎬' },
  { key: 'tela', label: '本地 tela H3', icon: '🎞️' },
  { key: 'local_engines', label: '本地引擎设置', icon: '⚙' },
  { key: 'export', label: '导出中心', icon: '⇩' },
  { key: 'support', label: '支持与服务', icon: '♡' },
];
type ThemeMode = 'dark' | 'light' | 'midnight' | 'sand';
const THEME_MODES: ThemeMode[] = ['dark', 'light', 'midnight', 'sand'];

const STATUS_LABEL: Record<string, string> = { verified: '已验证', partial: '部分验证', unverified: '未验证', deprecated: '已弃用' };
const MODEL_USE_LABEL: Record<string, string> = {
  local_generation: '本地生成', manual_workflow: '本地工作流', prompt_export: '在线模型 · 提示词适配', api_generation: '用户自有 API',
};

export function App({
  apiBase = '/api/v1',
  getAuthToken,
  confirmFn = (msg: string) => window.confirm(msg),
  alertFn = (msg: string) => window.alert(msg),
  initialProjectId,
}: {
  apiBase?: string;
  getAuthToken?: () => string;
  confirmFn?: (msg: string) => boolean;
  alertFn?: (msg: string) => void;
  initialProjectId?: string;
}) {
  const [api] = useState(() => createApi(apiBase, getAuthToken));

  const [page, setPage] = useState<Page>('projects');
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [shots, setShots] = useState<Shot[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [refCounts, setRefCounts] = useState<Record<string, number>>({});
  const [refDropShotId, setRefDropShotId] = useState<string | null>(null);

  const moveRefsToShot = useCallback(async (fromShotId: string, refIds: string[], toShotId: string, mode: 'move' | 'copy' = 'move') => {
    if (!project || fromShotId === toShotId || !refIds.length) return;
    await api(`/shots/${fromShotId}/reference-images/move`, {
      method: 'POST', body: JSON.stringify({ ref_ids: refIds, target_shot_id: toShotId, mode }),
    });
    await refreshShots(project.id);
    setNotice(mode === 'copy' ? `已将 ${refIds.length} 张参考图复制到新镜头` : `已将 ${refIds.length} 张参考图移动到新镜头`);
    window.dispatchEvent(new CustomEvent('cinepilot:refs-moved', { detail: { shotId: toShotId } }));
  }, [api, project]);
  const [previewRefs, setPreviewRefs] = useState<{ shotId: string; items: ShotReferenceImage[]; thumbs: Record<string, string> } | null>(null);
  type ShotMediaItem = ShotMedia;
  const [shotMedia, setShotMedia] = useState<Record<string, ShotMediaItem>>({});
  const [previewMode, setPreviewMode] = useState<'auto' | 'video' | 'ref'>('auto');
  const [previewVideoKey, setPreviewVideoKey] = useState('');
  const [savingVideoSelection, setSavingVideoSelection] = useState(false);

  useEffect(() => {
    if (!project) { setShotMedia({}); return; }
    let alive = true;
    const load = () => api<{ items: ShotMediaItem[] }>(`/projects/${project.id}/shot-media`)
      .then(r => {
        if (!alive) return;
        const map: Record<string, ShotMediaItem> = {};
        for (const it of r.items || []) map[it.shot_id] = it;
        setShotMedia(map);
      })
      .catch(() => undefined);
    void load();
    const timer = setInterval(() => { void load(); }, 10000);
    return () => { alive = false; clearInterval(timer); };
  }, [api, project?.id]);
  const [previewIdx, setPreviewIdx] = useState<number | null>(null);
  useEffect(() => { setPreviewIdx(null); setPreviewMode('auto'); setPreviewVideoKey(''); }, [selected]);
  const [name, setName] = useState('星空之约 MV');
  const [kind, setKind] = useState('music_video');
  const [ratio, setRatio] = useState('16:9');
  const [seconds, setSeconds] = useState(30);
  const [script, setScript] = useState('');
  const [scriptType, setScriptType] = useState('lyrics');
  const [notice, setNotice] = useState('');
  const [theme, setTheme] = useState<ThemeMode>(() => {
    const saved = typeof localStorage !== 'undefined' ? localStorage.getItem('cinepilot_theme') : null;
    return THEME_MODES.includes(saved as ThemeMode) ? saved as ThemeMode : 'dark';
  });
  const [fontScale, setFontScale] = useState<string>(() => {
    const saved = typeof localStorage !== 'undefined' ? localStorage.getItem('cinepilot_font_scale') : null;
    return saved && ['0.85', '0.95', '1', '1.1', '1.2', '1.3'].includes(saved) ? saved : '1';
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('cinepilot_theme', theme); } catch { /* storage unavailable */ }
  }, [theme]);

  useEffect(() => {
    document.documentElement.style.setProperty('--font-scale', fontScale);
    try { localStorage.setItem('cinepilot_font_scale', fontScale); } catch { /* storage unavailable */ }
  }, [fontScale]);
  const [busy, setBusy] = useState(false);
  const [exitRequested, setExitRequested] = useState(false);
  const [exitChecking, setExitChecking] = useState(false);
  const [needProjFor, setNeedProjFor] = useState<null | 'save' | 'draft' | 'assets'>(null);
  const [autoAssetsBusy, setAutoAssetsBusy] = useState(false);

  const [models, setModels] = useState<ModelVersion[]>([]);
  const [selectedModels, setSelectedModels] = useState<string[]>([]);
  const [compiledItems, setCompiledItems] = useState<CompiledItem[]>([]);
  const [evidenceModel, setEvidenceModel] = useState<ModelVersion | null>(null);
  const [evidenceItems, setEvidenceItems] = useState<Evidence[]>([]);
  const [dryRunItems, setDryRunItems] = useState<{ shot_id: string; model_version_id: string; url: string | null; method: string | null; headers: Record<string, string>; body: unknown; warnings?: string[]; block_reason?: string }[]>([]);
  const [showFeedback, setShowFeedback] = useState(false);
  const [fbCategory, setFbCategory] = useState('experience');
  const [fbRating, setFbRating] = useState(5);
  const [fbTitle, setFbTitle] = useState('');
  const [fbContent, setFbContent] = useState('');
  const [fbContact, setFbContact] = useState('');

  const [characters, setCharacters] = useState<Character[]>([]);
  const [scenes, setScenes] = useState<Scene[]>([]);
  const [props, setProps] = useState<Prop[]>([]);
  const [legacyAssets, setLegacyAssets] = useState<{ type: string; name: string; description: string }[] | null>(null);
  const [consistencyText, setConsistencyText] = useState('');

  // AI storyboard generation state
  const [targetCount, setTargetCount] = useState(0);
  const [draftJob, setDraftJob] = useState<JobInfo | null>(null);
  const [storyboardBusyMode, setStoryboardBusyMode] = useState<'draft' | null>(null);
  const [draftApplying, setDraftApplying] = useState<'append' | 'replace' | null>(null);
  const [jobHistory, setJobHistory] = useState<JobInfo[]>([]);
  const [revisions, setRevisions] = useState<ShotRevisionItem[]>([]);

  const fileRef = useRef<HTMLInputElement>(null);

  const alertError = (e: unknown) => setNotice(e instanceof Error ? e.message : String(e));

  const refreshProjects = useCallback(async () => {
    try { setProjects(await api<Project[]>('/projects')); } catch (e) { alertError(e); }
  }, [api]);

  const refreshModels = useCallback(async () => {
    try {
      const r = await api<{ items: ModelVersion[] }>('/model-versions');
      setModels(r.items);
      setSelectedModels(old => old.length ? old.filter(id => r.items.some(m => m.id === id && m.verification_status !== 'deprecated')) : r.items.filter(m => m.verification_status !== 'deprecated' && !m.is_fictional_test_model).slice(0, 2).map(m => m.id));
    } catch (e) { alertError(e); }
  }, [api]);

  const refreshShots = useCallback(async (id: string) => {
    const rows = await api<Shot[]>(`/projects/${id}/shots`);
    setShots(rows);
    setSelected(old => (rows.some(s => s.id === old) ? old : rows[0]?.id ?? null));
    api<{ items: ShotReferenceImage[] }>(`/projects/${id}/reference-images`).then(r => {
      const counts: Record<string, number> = {};
      for (const it of r.items) counts[it.shot_id] = (counts[it.shot_id] || 0) + 1;
      setRefCounts(counts);
    }).catch(() => setRefCounts({}));
    return rows;
  }, [api]);

  const refreshBible = useCallback(async (id: string) => {
    const [c, s, p] = await Promise.all([api<Character[]>(`/projects/${id}/characters`), api<Scene[]>(`/projects/${id}/scenes`), api<Prop[]>(`/projects/${id}/props`)]);
    setCharacters(c); setScenes(s); setProps(p);
  }, [api]);

  const refreshJobs = useCallback(async (pid: string) => {
    const r = await api<{ items: JobInfo[] }>(`/projects/${pid}/jobs`);
    setJobHistory(r.items);
  }, [api]);

  useEffect(() => {
    void (async () => {
      await refreshProjects();
      await refreshModels();
      if (initialProjectId) {
        const p = await api<Project>(`/projects/${initialProjectId}`);
        setProject(p);
      }
    })().catch(alertError);
  }, [refreshProjects, refreshModels, initialProjectId, api]);

  useEffect(() => {
    if (!project) return;
    void refreshShots(project.id).catch(alertError);
    void refreshBible(project.id).catch(alertError);
    void refreshJobs(project.id).catch(() => undefined);
    api<{ content: string; input_type: string }[]>(`/projects/${project.id}/scripts`)
      .then(rows => { if (rows[0]) { setScript(rows[0].content); setScriptType(rows[0].input_type); } else setScript(''); })
      .catch(() => setScript(''));
    try {
      const raw = localStorage.getItem('cinepilot-assets-' + project.id);
      if (raw) {
        const data = JSON.parse(raw);
        const legacy = [
          ...(data.characters || []).map((a: { name: string; description: string }) => ({ type: 'characters', name: a.name, description: a.description || '' })),
          ...(data.scenes || []).map((a: { name: string; description: string }) => ({ type: 'scenes', name: a.name, description: a.description || '' })),
        ];
        setLegacyAssets(legacy.length ? legacy : null);
      } else setLegacyAssets(null);
    } catch { setLegacyAssets(null); }
    setCompiledItems([]);
    setConsistencyText('');
    setDraftJob(null);
  }, [project?.id]);

  useEffect(() => {
    if (!project || !selected) { setRevisions([]); return; }
    api<{ items: ShotRevisionItem[] }>(`/shots/${selected}/revisions`)
      .then(r => setRevisions(r.items))
      .catch(() => setRevisions([]));
  }, [project?.id, selected, shots]);

  const openProject = (p: Project) => { setProject(p); setPage('storyboard'); setNotice(''); };

  const createProject = async () => {
    if (!name.trim() || !Number.isInteger(seconds) || seconds < 1 || seconds > 3600) { setNotice('请输入有效名称和 1～3600 秒的整数时长'); return; }
    setBusy(true);
    try {
      const p = await api<Project>('/projects', { method: 'POST', body: JSON.stringify({ name: name.trim(), project_type: kind, aspect_ratio: ratio, target_duration_ms: seconds * 1000, language: 'zh-CN' }) });
      await refreshProjects(); setProject(p); setPage('script'); setNotice('项目已创建');
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const createProjectAndBind = async (projName: string, projKind: string, ratio: string, secs: number): Promise<boolean> => {
    setBusy(true);
    try {
      const p = await api<Project>('/projects', {
        method: 'POST',
        body: JSON.stringify({ name: projName.trim(), project_type: projKind, aspect_ratio: ratio, target_duration_ms: Math.round(secs * 1000), language: 'zh-CN' }),
      });
      await refreshProjects();
      setProject(p);
      return true;
    } catch (e) { alertError(e); return false; } finally { setBusy(false); }
  };

  const deleteProject = async (p: Project) => {
    if (!confirmFn(`确定删除项目「${p.name}」及其剧本、镜头、角色场景？此操作不可撤销。`)) return;
    setBusy(true);
    try {
      await api(`/projects/${p.id}`, { method: 'DELETE' });
      if (project?.id === p.id) { setProject(null); setShots([]); }
      await refreshProjects(); setNotice('项目已删除');
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const saveScript = async () => {
    if (!project) { setNeedProjFor('save'); return; }
    if (!script.trim()) { setNotice('剧本不能为空'); return; }
    if (new TextEncoder().encode(script).length > 100 * 1024) { setNotice('剧本超过 100KB 上限，请拆分后保存'); return; }
    setBusy(true);
    try {
      await api(`/projects/${project.id}/scripts`, { method: 'POST', body: JSON.stringify({ input_type: scriptType, content: script }) });
      setNotice('剧本修订已保存到数据库（旧版本保留）');
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const generateStoryboard = async () => {
    if (!Number.isInteger(targetCount) || targetCount < 1 || targetCount > 100) {
      alertFn('请填写目标镜头数，范围为 1～100。');
      return;
    }
    if (!project) { setNeedProjFor('draft'); setNotice('歌词已保留：请先选择或新建一个项目来存放分镜'); return; }
    setStoryboardBusyMode('draft');
    setBusy(true);
    try {
      // Save latest script first so the planner uses exactly what is in the editor
      if (script.trim()) {
        await api(`/projects/${project.id}/scripts`, { method: 'POST', body: JSON.stringify({ input_type: scriptType, content: script }) });
      }
      const idem = `ui-${project.id}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const job = await api<JobInfo>(`/projects/${project.id}/storyboard-jobs`, {
        method: 'POST',
        headers: { 'Idempotency-Key': idem },
        body: JSON.stringify({ target_shot_count: targetCount, preserve_existing: true }),
      });
      await refreshJobs(project.id);
      if (job.status === 'failed') {
        setNotice(`生成失败：${job.error?.message || '未知错误'}（原分镜保持不变）`);
      } else {
        setDraftJob(job);
        setNotice(`已生成 ${job.result?.shots.length || 0} 个分镜草稿（未修改现有分镜，确认后再导入）`);
      }
    } catch (e) { alertError(e); } finally { setBusy(false); setStoryboardBusyMode(null); }
  };

  useEffect(() => {
    if (!project || !needProjFor) return;
    const kind = needProjFor;
    setNeedProjFor(null);
    if (kind === 'save') void saveScript();
    else if (kind === 'assets') void generateAssetsFromScript();
    else void generateStoryboard();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project?.id, needProjFor]);

  const applyDraft = async (jobId: string, mode: 'append' | 'replace') => {
    if (!project) return;
    if (mode === 'replace' && !confirmFn('确定用草稿替换当前项目全部镜头吗？（原镜头挂的参考图也会一并删除）')) return;
    setDraftApplying(mode);
    setBusy(true);
    try {
      const r = await api<{ assets?: AssetSummary }>(`/jobs/${jobId}/apply?mode=${mode}`, { method: 'POST' });
      await refreshShots(project.id);
      await refreshBible(project.id);
      setProject(await api<Project>(`/projects/${project.id}`));
      setDraftJob(null);
      setNotice(`草稿已导入（${mode === 'replace' ? '替换' : '追加'}模式）${assetNoticeText(r?.assets)}`);
    } catch (e) { alertError(e); } finally { setBusy(false); setDraftApplying(null); }
  };

  const backfillAssets = async (jobId: string) => {
    if (!project) return;
    setBusy(true);
    try {
      const r = await api<{ bound_shot_count: number; assets: AssetSummary }>(`/jobs/${jobId}/assets`, { method: 'POST' });
      await refreshShots(project.id);
      await refreshBible(project.id);
      setNotice(`已按该草稿补建角色与场景卡，关联了 ${r.bound_shot_count} 个已导入镜头${assetNoticeText(r.assets)}`);
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const restoreRevision = async (revisionNo: number) => {
    const current = shots.find(s => s.id === selected);
    if (!current || !project) return;
    if (!confirmFn(`确定将当前镜头恢复到历史版本 #${revisionNo} 吗？（当前版本会保留在版本记录中）`)) return;
    setBusy(true);
    try {
      await api<Shot>(`/shots/${current.id}/revisions/${revisionNo}/restore`, { method: 'POST', body: JSON.stringify({ expected_version: current.version }) });
      await refreshShots(project.id);
      setNotice(`已恢复至版本 #${revisionNo} 的内容（新版本号已递增）`);
    } catch (e) { alertError(e); await refreshShots(project.id).catch(() => undefined); } finally { setBusy(false); }
  };

  const addShot = async (action = '请填写镜头描述') => {
    if (!project) { setNotice('请先创建项目'); return; }
    setBusy(true);
    try {
      const start = shots.reduce((n, s) => Math.max(n, s.start_ms + s.duration_ms), 0);
      const row = await api<Shot>(`/projects/${project.id}/shots`, {
        method: 'POST',
        body: JSON.stringify({ name: `镜头 ${String(shots.length + 1).padStart(3, '0')}`, order_index: shots.length, start_ms: start, duration_ms: 5000, shot_size: 'medium', camera_angle: 'eye_level', camera_motion: 'static', action }),
      });
      await refreshShots(project.id);
      setProject(await api<Project>(`/projects/${project.id}`));
      setSelected(row.id); setPage('storyboard'); setNotice('镜头已创建');
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const updateShot = async (changes: Record<string, unknown>) => {
    const current = shots.find(s => s.id === selected);
    if (!current || !project) return;
    setBusy(true);
    let saved = false;
    try {
      const updated = await api<Shot>(`/shots/${current.id}`, { method: 'PATCH', body: JSON.stringify({ expected_version: current.version, changes }) });
      saved = true;
      setShots(old => old.map(s => (s.id === updated.id ? updated : s)));
      setNotice('镜头已保存，正在生成视觉提示词…');
      const generated = await api<Shot & { generation_note: string; visual_prompt_mode: string }>(
        `/shots/${current.id}/generate-visual-prompt`,
        { method: 'POST', body: JSON.stringify({ expected_version: updated.version }) },
      );
      setShots(old => old.map(s => (s.id === generated.id ? generated : s)));
      const modes: Record<string, string> = { t2va: '文生视频', ref2va: '参考图', fl2va: '首尾帧' };
      setNotice(`镜头已保存 · ${modes[generated.visual_prompt_mode] || generated.visual_prompt_mode} · ${generated.generation_note}`);
    } catch (e) {
      if (saved && (e as Error & { status?: number })?.status === 405) {
        setNotice('镜头修改已保存。运行中的后端版本过旧，请退出原后端并重新启动 CinePilot 后再生成提示词。');
      } else if (saved) setNotice('镜头修改已保存，提示词生成失败：' + (e instanceof Error ? e.message : String(e)));
      else alertError(e);
      await refreshShots(project.id).catch(() => undefined);
    } finally { setBusy(false); }
  };

  const saveVideoSelection = async (shotId: string, video: ShotVideo | null) => {
    setSavingVideoSelection(true);
    try {
      const item = await api<ShotMediaItem>(`/shots/${shotId}/video-selection`, video
        ? { method: 'PUT', body: JSON.stringify({ source: video.source, job_id: video.job_id, filename: video.filename }) }
        : { method: 'DELETE' });
      setShotMedia(old => ({ ...old, [shotId]: item }));
      setPreviewVideoKey(item.video ? videoKey(item.video) : '');
      setPreviewMode('video');
      setNotice(video ? '已设为采用版本，合成与导出将默认使用此视频' : '已恢复自动采用最新视频');
    } catch (e) { setNotice('保存采用版本失败：' + (e instanceof Error ? e.message : String(e))); }
    finally { setSavingVideoSelection(false); }
  };

  const generateAssetsFromScript = async () => {
    if (!project) { setNeedProjFor('assets'); setNotice('角色和场景需要保存在项目里：请先选择或新建一个项目'); return; }
    if (!script.trim()) { setNotice('请先填写故事 / 歌词，再自动生成角色和场景'); return; }
    setAutoAssetsBusy(true);
    try {
      try { await api(`/projects/${project.id}/scripts`, { method: 'POST', body: JSON.stringify({ input_type: scriptType, content: script }) }); } catch { /* non-fatal */ }
      const r = await api<{ assets?: AssetSummary }>(`/projects/${project.id}/script-assets`, {
        method: 'POST', body: JSON.stringify({ content: script, input_type: scriptType }),
      });
      await refreshBible(project.id);
      const s = r.assets;
      const parts: string[] = [];
      if (s?.created_characters.length) parts.push(`新建角色：${s.created_characters.join('、')}`);
      if (s?.created_scenes.length) parts.push(`新建场景：${s.created_scenes.join('、')}`);
      if (s?.created_props?.length) parts.push(`新建道具：${s.created_props.join('、')}`);
      const reused = (s?.reused_characters.length || 0) + (s?.reused_scenes.length || 0) + (s?.reused_props?.length || 0);
      if (reused) parts.push(`复用已有卡 ${reused} 张`);
      setNotice('已自动生成角色、场景和道具' + (parts.length ? '：' + parts.join('；') : '') + '。确认后可继续生成 AI 分镜');
    } catch (e) { alertError(e); } finally { setAutoAssetsBusy(false); }
  };

  const runConsistency = async () => {
    if (!project) return;
    setBusy(true);
    try {
      const r = await api<{ issue_count: number; results: { action: string; issues: Issue[] }[]; timeline_issues: Issue[] }>(`/projects/${project.id}/consistency/check`, { method: 'POST', body: JSON.stringify({}) });
      const lines: string[] = [];
      r.results.forEach((res, i) => {
        if (res.issues.length) lines.push(`镜头 ${i + 1}「${res.action.slice(0, 16)}」：\n` + res.issues.map(iss => `  ⚠ [${iss.severity}] ${iss.explanation} → ${iss.proposed_action || ''}`).join('\n'));
      });
      if (r.timeline_issues.length) lines.push('时间线提示：\n' + r.timeline_issues.map(t => `  [${t.severity}] ${t.explanation}`).join('\n'));
      setConsistencyText(lines.length ? lines.join('\n\n') : `一致性检查通过（共检查 ${r.results.length} 个镜头，无锁定属性冲突）。`);
      setNotice('一致性检查完成');
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const compile = async () => {
    if (!shots.length || !selectedModels.length) { setNotice('需要至少一个镜头和一个目标模型版本'); return; }
    setBusy(true);
    try {
      const r = await api<{ items: CompiledItem[] }>('/prompts/compile', { method: 'POST', body: JSON.stringify({ shot_ids: shots.map(s => s.id), model_version_ids: selectedModels, include_compatibility: true }) });
      setCompiledItems(r.items);
      setDryRunItems([]);
      setNotice(`已为 ${shots.length} 个镜头 × ${selectedModels.length} 个模型版本生成编译快照（未验证参数已标注警告）`);
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const previewDryRun = async () => {
    if (!shots.length || !selectedModels.length) { setNotice('需要至少一个镜头和一个目标模型版本'); return; }
    setBusy(true);
    try {
      const r = await api<{ items: typeof dryRunItems }>('/generation/preview', { method: 'POST', body: JSON.stringify({ shot_ids: shots.slice(0, 5).map(s => s.id), model_version_ids: selectedModels }) });
      setDryRunItems(r.items);
      setNotice(`已生成 ${r.items.length} 条离线 dry-run 请求预览（仅本地构造，未发送任何网络请求、不扣费）`);
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const submitFeedback = async () => {
    if (!fbContent.trim() || fbContent.trim().length < 2) { setNotice('请填写至少 2 个字的反馈内容'); return; }
    setBusy(true);
    try {
      await api('/feedback', {
        method: 'POST',
        body: JSON.stringify({ project_id: project?.id ?? null, page_area: page, category: fbCategory, rating: fbRating, title: fbTitle, content: fbContent, contact: fbContact }),
      });
      setShowFeedback(false); setFbContent(''); setFbTitle('');
      setNotice('感谢反馈！内容已保存到本地数据库（可在导出反馈汇总中下载 Markdown）');
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const showEvidence = async (m: ModelVersion) => {
    setEvidenceModel(m);
    try {
      const r = await api<{ items: Evidence[] }>(`/model-versions/${m.id}/evidence`);
      setEvidenceItems(r.items);
    } catch (e) { alertError(e); setEvidenceItems([]); }
  };

  const download = async (ext: 'json' | 'csv' | 'md') => {
    if (!project) { setNotice('请先创建或选择项目'); return; }
    setBusy(true);
    try {
      const headers: Record<string, string> = {};
      const tok = getAuthToken?.();
      if (tok) headers['Authorization'] = `Bearer ${tok}`;
      const res = await fetch(`${apiBase}/projects/${project.id}/export?format=${ext}&include_prompts=true`, { headers });
      if (!res.ok) { const b = await res.json().catch(() => null); throw new Error(b?.error?.message || `导出失败 HTTP ${res.status}`); }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${project.name.replace(/[\\/:*?"<>|]/g, '_')}.${ext}`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice(`已从后端导出正式 ${ext.toUpperCase()} 制作包（schema_version 1.0.0）`);
    } catch (e) { alertError(e); } finally { setBusy(false); }
  };

  const importJson = async (file: File) => {
    setBusy(true);
    try {
      const text = await file.text();
      const data = JSON.parse(text);
      const r = await api<{ project: { id: string }; shots_created: number }>('/projects/import', { method: 'POST', body: JSON.stringify(data) });
      await refreshProjects();
      const p = await api<Project>(`/projects/${r.project.id}`);
      setProject(p); setPage('storyboard');
      setNotice(`导入成功：新建项目「${p.name}」（${r.shots_created} 个镜头），未覆盖原项目`);
    } catch (e) { alertError(e); } finally { setBusy(false); if (fileRef.current) fileRef.current.value = ''; }
  };

  const current = shots.find(s => s.id === selected);

  const exitBackend = async () => {
    if (exitChecking) return;
    setExitChecking(true);
    try {
      const state = await api<{ available: boolean }>('/system/shutdown');
      if (!state.available) { setNotice('当前后端未使用 CinePilot 启动器，请先通过启动脚本重新启动。'); return; }
      if (!confirmFn('退出 CinePilot 后端？系统会先检查任务，并停止由本后端启动的空闲引擎。')) return;
      await api('/system/shutdown', { method: 'POST', headers: { 'X-CinePilot-Control': 'shutdown' }, body: JSON.stringify({ confirm: true }) });
      setExitRequested(true);
    } catch (e) { alertError(e); } finally { setExitChecking(false); }
  };

  if (exitRequested) return <main className="panel" style={{ maxWidth: 600, margin: '12vh auto', padding: 24 }}>
    <h1>CinePilot 正在退出</h1>
    <p>后端正在完成清理。再次使用时请运行 CinePilot 启动脚本。</p>
  </main>;

  return <div className="app">
    <aside className="sidebar">
      <div className="brand"><span className="brandIcon">▶</span><span>CinePilot<small>AI Director Studio</small></span></div>
      <nav>{PAGES.map(p => <button key={p.key} aria-label={p.label} aria-current={page === p.key ? 'page' : undefined} className={page === p.key ? 'active' : ''} onClick={() => setPage(p.key)}><span className="navIcon" aria-hidden="true">{p.icon}</span>{p.label}</button>)}</nav>
      <div className="sidebarFoot"><span>◉</span><div>Creator<small>本地开发版本 · v0.5</small></div></div>
    </aside>
    <main className="main">
      <header className="topbar">
        <div>
          <div className="projectLine">
            <div className="projectAvatar">✦</div>
            <div><h1>{project?.name || 'CinePilot Studio'}</h1><span className="meta">{project ? `时长：${project.target_duration_ms / 1000}秒　画幅：${project.aspect_ratio}` : '多模型 AI 视频创作工作台'}</span></div>
            {project && <span className="tag">{project.project_type === 'music_video' ? 'MV' : project.project_type}</span>}
          </div>
        </div>
        <div className="row">
          {project && <button onClick={() => setPage('projects')}>切换项目</button>}
          <button className="primary" onClick={() => setPage('export')}>⇩ 导出</button>
          <div className="appearanceBar">
            <label>外观
              <select aria-label="界面主题" value={theme} onChange={e => setTheme(e.target.value as ThemeMode)}>
                <option value="dark">🌙 暗色 · 紫夜</option>
                <option value="midnight">🌌 暗色 · 深海</option>
                <option value="light">☀️ 浅色 · 云雾</option>
                <option value="sand">🌤️ 浅色 · 暖沙</option>
              </select>
            </label>
            <label>字号
              <select aria-label="界面字号" value={fontScale} onChange={e => setFontScale(e.target.value)}>
                <option value="0.85">小（85%）</option>
                <option value="0.95">紧凑（95%）</option>
                <option value="1">标准（100%）</option>
                <option value="1.1">大（110%）</option>
                <option value="1.2">特大（120%）</option>
                <option value="1.3">超大（130%）</option>
              </select>
            </label>
          </div>
          <button onClick={() => setShowFeedback(true)}>💬 反馈</button>
          <button type="button" disabled={busy || exitChecking} onClick={() => void exitBackend()}>{exitChecking ? '正在检查退出…' : '退出后端'}</button>
        </div>
      </header>
      <p className="notice" role="status" aria-live="polite">{busy ? '正在处理… ' : ''}{notice}</p>

      {page === 'projects' && <div className="grid two">
        <section className="panel">
          <h2>＋ 创建新项目</h2>
          <label className="field">项目名称<input value={name} maxLength={80} onChange={e => setName(e.target.value)} /></label>
          <label className="field">项目类型<select value={kind} onChange={e => setKind(e.target.value)}><option value="music_video">音乐 MV</option><option value="advertisement">广告短片</option><option value="short_film">剧情短片</option></select></label>
          <div className="grid two">
            <label className="field">画幅<select value={ratio} onChange={e => setRatio(e.target.value)}><option>16:9</option><option>9:16</option><option>1:1</option></select></label>
            <label className="field">时长（秒）<input type="number" min="1" max="3600" value={seconds} onChange={e => setSeconds(Number(e.target.value))} /></label>
          </div>
          <div className="row">
            <button className="primary" disabled={busy} onClick={createProject}>✦ 创建项目</button>
            <button disabled={busy} onClick={() => fileRef.current?.click()}>导入 JSON 制作包</button>
            <input ref={fileRef} type="file" accept=".json,application/json" style={{ display: 'none' }} onChange={e => { const f = e.target.files?.[0]; if (f) void importJson(f); }} />
          </div>
        </section>
        <section className="panel">
          <h2>我的项目</h2>
          {projects.length === 0 ? <div className="empty">暂无项目，创建一个开始创作。</div> : <div className="projectGrid">{projects.map(p => <div className="assetCard" key={p.id}>
            <button className="projectCard" style={{ width: '100%', border: 'none', background: 'transparent', padding: 0 }} onClick={() => openProject(p)}><strong>{p.name}</strong><span>{p.aspect_ratio} · {p.target_duration_ms / 1000}秒</span><small>打开项目 →</small></button>
            <div className="row" style={{ marginTop: 10 }}><button onClick={() => { setProject(p); setPage('script'); }}>编辑信息</button><button onClick={() => void deleteProject(p)}>删除</button></div>
          </div>)}</div>}
          {project && <ProjectEdit key={project.id} project={project} onSaved={p => { setProject(p); void refreshProjects(); setNotice('项目信息已更新'); }} onError={alertError} api={api} />}
        </section>
      </div>}

      {page === 'script' && <>
      <LlmSettingsPanel api={api} onNotice={setNotice} />
      <ScriptWriterPanel
        api={api} contentType={scriptType}
        onApplyText={(text, type) => { setScript(text); setScriptType(type); }}
        onNotice={setNotice}
      />
      <section className="panel scriptPanel">
        <div className="row space"><h2>✦ AI 导演 / 剧本输入</h2><span className="tag">修订持久化 + LLM 分镜生成</span></div>
        <p className="hint">剧本保存为不可变修订版本。点击「生成 AI 分镜草稿」会调用后端分镜规划任务（默认使用本地内置 Mock Provider，零费用、不联网；也可由运维配置真实 LLM）。草稿生成后先预览，确认后才会导入当前项目，失败不会覆盖原分镜。</p>
        <label className="field">输入类型<select value={scriptType} onChange={e => setScriptType(e.target.value)}><option value="lyrics">歌词 MV</option><option value="script">故事 / 剧本</option><option value="advertisement">广告创意</option><option value="custom">自定义</option></select></label>
        <label className="field">故事 / 歌词<textarea className="large" value={script} onChange={e => setScript(e.target.value)} placeholder="夜晚，城市灯光倒映在雨后的街道上。女主站在窗前，缓缓抬头望向天空……" style={{ fontSize: 'calc(12.5px * var(--font-scale))', lineHeight: 1.6 }} /></label>
        <AssetsBiblePanel
          api={api} apiBase={apiBase} getAuthToken={getAuthToken} project={project} characters={characters} scenes={scenes} busy={busy}
          onNotice={setNotice} onError={alertError} confirmFn={confirmFn}
          refreshBible={refreshBible} refreshShots={refreshShots}
          legacyAssets={legacyAssets} onLegacyMigrated={() => setLegacyAssets(null)}
          onAutoGenerate={generateAssetsFromScript} autoGenerating={autoAssetsBusy}
          propCount={props.length} propsContent={<PropsPanel api={api} apiBase={apiBase} getAuthToken={getAuthToken} props={props}
            refresh={refreshBible} refreshShots={refreshShots} busy={busy} onNotice={setNotice} onError={alertError} />}
        />
        <label className="field" style={{ maxWidth: 240 }}>目标镜头数<input type="number" min={0} max={100} step={1} value={targetCount} onFocus={e => e.currentTarget.select()} onChange={e => setTargetCount(Math.max(0, Math.min(100, Math.trunc(Number(e.target.value) || 0))))} /></label>
        <div className="row">
          <button disabled={busy || !script.trim()} onClick={saveScript}>▣ 保存剧本修订</button>
          <button className="primary" disabled={busy || !script.trim()} aria-busy={storyboardBusyMode === 'draft'} onClick={() => void generateStoryboard()}>{storyboardBusyMode === 'draft' ? <><span className="workingSpinner" aria-hidden="true" />正在生成 AI 分镜草稿…</> : '✦ 生成 AI 分镜草稿（保留现有）'}</button>
          <button disabled={!project} onClick={() => setPage('storyboard')}>进入分镜工作台 →</button>
          <ScriptOptimizeBar api={api} script={script} contentType={scriptType}
            onApplyText={(text, type) => { setScript(text); setScriptType(type); }}
            onNotice={setNotice} />
        </div>

        {!project && script.trim() && (
          <div className="panel insetBox" style={{ marginTop: 12, border: '1px dashed #a58cff' }} role="region" aria-label="选择项目以继续">
            <strong>📁 当前还没打开项目 —— 你的内容已保留在上方文本框中</strong>
            <p className="hint">分镜、角色和参考图都保存在具体项目下。新建一个项目或打开现有项目后，即可一键生成分镜草稿：</p>
            <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <button type="button" className="primary" disabled={busy}
                onClick={async () => {
                  const title = script.trim().split('\n')[0].replace(/[《》\[\]]/g, '').slice(0, 14) || '新作品';
                  const kindPending = needProjFor || 'draft';
                  await createProjectAndBind(`${title}（AI 创作）`, scriptType === 'lyrics' ? 'music_video' : 'short_film', '16:9', 30);
                  setNeedProjFor(kindPending);
                }}>
                ＋ 一键新建项目并继续
              </button>
              {projects.length > 0 && (
                <select aria-label="选择已有项目绑定" defaultValue="" onChange={e => {
                  const p = projects.find(x => x.id === e.target.value);
                  if (p) setProject(p);
                }} style={{ width: 'auto', minWidth: 240 }}>
                  <option value="" disabled>或选择已有项目打开…</option>
                  {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              )}
            </div>
          </div>
        )}

        {draftJob?.result && <div className="panel" style={{ marginTop: 16 }}>
          <div className="row space"><h2>分镜草稿预览（任务 {draftJob.job_id.slice(0, 8)}）</h2><span className="tag">{draftJob.result.shots.length} 个镜头</span></div>
          <p className="hint">{draftJob.result.story_summary}</p>
          {((draftJob.result.characters?.length ?? 0) > 0 || (draftJob.result.scenes?.length ?? 0) > 0) && <div className="assetCard" style={{ marginBottom: 10 }}>
            <strong>导入时自动建卡（同名已有卡会直接复用，不会重复创建）</strong>
            {(draftJob.result.characters?.length ?? 0) > 0 && <div className="hint">角色：{draftJob.result.characters!.map(c => c.name + (c.appearance_en ? '（含英文外观）' : '')).join('、')}</div>}
            {(draftJob.result.scenes?.length ?? 0) > 0 && <div className="hint">场景：{draftJob.result.scenes!.map(s => s.name || (s.summary || s.scene_label || '').slice(0, 16)).join('、')}</div>}
          </div>}
          <div style={{ maxHeight: 260, overflow: 'auto' }}>
            {draftJob.result.shots.map((s, i) => <div key={i} className="assetCard" style={{ marginBottom: 8 }}><strong>S{String(i + 1).padStart(3, '0')}</strong> [{s.shot_size} · {s.camera_motion} · {(s.duration_ms / 1000).toFixed(1)}s] {s.action}<div className="hint">{s.narrative_purpose}</div></div>)}
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <button className="primary" disabled={busy} aria-busy={draftApplying === 'append'} onClick={() => void applyDraft(draftJob.job_id, 'append')}>{draftApplying === 'append' ? <><span className="workingSpinner" aria-hidden="true" />正在导入草稿…</> : '追加导入到当前项目'}</button>
            <button disabled={busy} aria-busy={draftApplying === 'replace'} onClick={() => void applyDraft(draftJob.job_id, 'replace')}>{draftApplying === 'replace' ? <><span className="workingSpinner" aria-hidden="true" />正在替换分镜…</> : '替换当前项目分镜'}</button>
            <button onClick={() => setDraftJob(null)}>放弃草稿</button>
          </div>
        </div>}

        {jobHistory.length > 0 && <div style={{ marginTop: 18 }}>
          <h2>最近生成任务</h2>
          {jobHistory.slice(0, 5).map(j => <div key={j.job_id} className="row space" style={{ padding: '6px 0', borderBottom: '1px solid var(--border-divider)', fontSize: 12 }}>
            <span>任务 {j.job_id.slice(0, 8)} · 状态 {j.status}{j.error ? ` · 失败原因：${j.error.message}` : j.result ? ` · ${j.result.shots.length} 个镜头` : ''}</span>
            {j.status === 'succeeded' && j.result && <span className="row">
              <button onClick={() => setDraftJob(j)}>查看/导入草稿</button>
              <button disabled={busy} title="已经导入过该草稿、但当时没有生成角色/场景卡时使用：按草稿补建缺失的卡，并关联动作描述一致的已导入镜头（不改动已有卡和已有关联）" onClick={() => void backfillAssets(j.job_id)}>补建角色与场景</button>
            </span>}
          </div>)}
        </div>}
      </section>
      </>}

      {page === 'storyboard' && <div className="workspace">
        <section className="panel shotList">
          <div className="row space"><h2>镜头列表</h2><span className="hint">({shots.length})</span></div>
          {shots.length === 0 ? <p className="hint">暂无镜头，点击下方按钮添加。</p> : shots.map((s, i) => <button
            className={'shotItem ' + (selected === s.id ? 'on' : '')} key={s.id}
            onClick={() => setSelected(s.id)}
            onDragOver={e => {
              if (getActiveRefDrag() || e.dataTransfer.types.includes(REF_DRAG_MIME)) {
                e.preventDefault();
                e.dataTransfer.dropEffect = 'move';
                setRefDropShotId(s.id);
              }
            }}
            onDragLeave={() => setRefDropShotId(prev => (prev === s.id ? null : prev))}
            onDrop={e => {
              e.preventDefault();
              setRefDropShotId(null);
              const drag = getActiveRefDrag() || (() => { try { return JSON.parse(e.dataTransfer.getData(REF_DRAG_MIME)); } catch { return null; } })();
              if (drag && drag.fromShotId && drag.fromShotId !== s.id && drag.refIds?.length) {
                void moveRefsToShot(drag.fromShotId, drag.refIds, s.id);
              }
            }}
            style={refDropShotId === s.id ? { outline: '2px dashed #38a8ff', background: 'rgba(56, 168, 255, 0.18)' } : undefined}
            title="把参考图拖到此处即可移入该镜头">
            <span className="miniThumb" title={refCounts[s.id] ? `${refCounts[s.id]} 张参考图` : '暂无参考图'}>{refCounts[s.id] ? `🖼${refCounts[s.id]}` : '✦'}</span>
            <span className="shotLabel"><strong>S{String(i + 1).padStart(3, '0')}</strong><small>{shotDisplayName(s, i)}</small></span>
            <small>{s.review_status === 'approved' ? '✓ 已通过' : s.review_status === 'revision' ? '↻ 需修改' : '待审'} · {s.duration_ms / 1000}s</small>
          </button>)}
          <button className="wideButton" disabled={!project || busy} onClick={() => void addShot()}>＋ 添加镜头</button>
        </section>
        <section className="panel centerPanel">
          <div className="row space"><h2>{current ? `镜头预览（顺序 #${current.order_index + 1}）` : '镜头预览'}</h2><span className="hint">{current ? `v${current.version}` : '0 / 0'}</span></div>
          {current && <div className="assetCard" style={{ margin: '10px 0', display: 'grid', gap: 8 }}>
            <strong>镜头审片</strong>
            <div className="row">
              <select aria-label="审片状态" value={current.review_status || 'pending'} onChange={async e => {
                try { await api(`/shots/${current.id}`, { method: 'PATCH', body: JSON.stringify({ expected_version: current.version, changes: { review_status: e.target.value } }) }); await refreshShots(current.project_id); }
                catch (err) { alertError(err); }
              }}><option value="pending">待审</option><option value="approved">已通过</option><option value="revision">需修改</option></select>
              <input aria-label="审片备注" defaultValue={current.review_note || ''} placeholder="审片备注" style={{ flex: 1 }} onBlur={async e => {
                if (e.target.value === (current.review_note || '')) return;
                try { await api(`/shots/${current.id}`, { method: 'PATCH', body: JSON.stringify({ expected_version: current.version, changes: { review_note: e.target.value } }) }); await refreshShots(current.project_id); }
                catch (err) { alertError(err); }
              }} />
            </div>
          </div>}
          <div className="preview">
            {current && shotMedia[current.id]?.video && <div className="previewTopBar">
              <span style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <button type="button" className={previewMode !== 'ref' ? 'on' : ''} onClick={() => setPreviewMode('video')}>▶ 成片</button>
                <button type="button" className={previewMode === 'ref' ? 'on' : ''} onClick={() => setPreviewMode('ref')}>参考图</button>
              </span>
            </div>}
            {(() => {
              const mediaItem = current ? shotMedia[current.id] : undefined;
              const previewVideo = mediaItem?.video_versions?.find(v => videoKey(v) === previewVideoKey) || mediaItem?.video;
              const videoUrl = previewVideo?.download_url || '';
              const hasVideo = Boolean(videoUrl);
              const showVideo = hasVideo && previewMode !== 'ref';
              if (showVideo) {
                return <>
                  <video key={videoUrl} src={videoUrl} controls loop muted={false} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'contain', background: '#000' }} />
                  {previewVideo?.stale && <div className="previewBadge" style={{ top: 44, bottom: 'auto', color: '#fbbf24' }}>⚠ 提示词已修改，此视频为旧版素材</div>}
                </>;
              }
              const imgs = current && previewRefs?.shotId === current.id ? previewRefs.items : [];
              const thumbs = current && previewRefs?.shotId === current.id ? previewRefs.thumbs : {};
              const defaultPos = Math.max(0, imgs.findIndex(i => i.role === 'first_frame'));
              const pos = Math.min(previewIdx ?? defaultPos, Math.max(0, imgs.length - 1));
              const active = imgs[pos];
              if (active && thumbs[active.id]) {
                return <>
                  <img src={thumbs[active.id]} alt={active.original_name} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'contain' }} />
                  <div className="previewBadge">{active.role_label} · 参考图 {pos + 1}/{imgs.length}</div>
                  {imgs.length > 1 && <div className="previewStrip">
                    {imgs.map((it, i) => <button key={it.id} type="button" onClick={() => setPreviewIdx(i)} className={i === pos ? 'on' : ''} title={it.original_name}>
                      {thumbs[it.id] ? <img src={thumbs[it.id]} alt="" /> : it.order_index + 1}
                    </button>)}
                  </div>}
                </>;
              }
              return <>
                <div className="star">✦</div>
                <p>{current?.action || '选择左侧镜头，查看镜头描述'}</p>
                <small>{current ? `概念预览（未挂参考图）· 开始 ${(current.start_ms / 1000).toFixed(1)}s · 时长 ${(current.duration_ms / 1000).toFixed(1)}s` : '概念画面占位'}</small>
              </>;
            })()}
          </div>
          {current && shotMedia[current.id] && previewMode !== 'ref' && <ShotVideoVersions
            media={shotMedia[current.id]} previewKey={previewVideoKey} busy={savingVideoSelection}
            onPreview={key => { setPreviewVideoKey(key); setPreviewMode('video'); }}
            onAdopt={video => void saveVideoSelection(current.id, video)} />}
          <div className="filmstrip">{shots.map((s, i) => {
            const thumb = s.id === current?.id && previewRefs?.shotId === s.id ? previewRefs.items.find(it => previewRefs.thumbs[it.id]) : undefined;
            const url = thumb && previewRefs ? previewRefs.thumbs[thumb.id] : '';
            return <button key={s.id} className={'frame ' + (selected === s.id ? 'on' : '')} onClick={() => setSelected(s.id)}
              onDragOver={e => { if (getActiveRefDrag() || e.dataTransfer.types.includes(REF_DRAG_MIME)) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; } }}
              onDrop={e => {
                const drag = getActiveRefDrag() || (() => { try { return JSON.parse(e.dataTransfer.getData(REF_DRAG_MIME)); } catch { return null; } })();
                if (drag && drag.fromShotId && drag.fromShotId !== s.id && drag.refIds?.length) {
                  e.preventDefault();
                  void moveRefsToShot(drag.fromShotId, drag.refIds, s.id);
                }
              }}>
              {url ? <img src={url} alt="" style={{ width: '100%', height: 36, objectFit: 'cover', borderRadius: 4, display: 'block' }} /> : <span>✦　✧</span>}
              <small>S{String(i + 1).padStart(3, '0')} · {s.duration_ms / 1000}s</small>
            </button>;
          })}</div>
          {current && <ShotReferencePanel key={current.id} api={api} apiBase={apiBase} getAuthToken={getAuthToken} shot={current} disabled={busy}
            shots={shots} onNotice={setNotice} confirmFn={confirmFn}
            onMoveToShot={async (refIds, targetShotId, mode) => { await moveRefsToShot(current.id, refIds, targetShotId, mode); }}
            onChanged={items => setRefCounts(old => (old[current.id] === items.length ? old : { ...old, [current.id]: items.length }))}
            onThumbsChange={(thumbs, items) => setPreviewRefs(old => (old?.shotId === current.id && old.items === items && old.thumbs === thumbs) ? old : { shotId: current.id, items, thumbs })} />}
          {current && <div className="panel insetBox" style={{ marginTop: 14 }}>
            <h2>历史版本（F011）</h2>
            {revisions.length === 0 ? <p className="hint">暂无版本记录</p> : revisions.map(r => <div key={r.revision_no} className="row space" style={{ fontSize: 12, padding: '5px 0', borderBottom: '1px solid var(--border-divider)' }}>
              <span>#{r.revision_no} · {r.snapshot.action?.slice(0, 14) || ''}（{r.change_reason}）</span>
              <button disabled={busy || r.revision_no === current.version} onClick={() => void restoreRevision(r.revision_no)}>恢复此版本</button>
            </div>)}
          </div>}
        </section>
        <section className="panel inspector">
          <div className="row space"><h2>镜头设置</h2><button disabled={!project} onClick={runConsistency}>一致性检查</button></div>
          {current
            ? <ShotInspector key={current.id + '-' + current.version} shot={current} characters={characters} scenes={scenes} props={props} disabled={busy} onSave={updateShot} alertFn={alertFn} api={api} setNotice={setNotice} />
            : <p className="hint">选择镜头后可编辑时长、景别、机位、运镜、场景与角色引用。</p>}
          {consistencyText && <pre className="output" style={{ marginTop: 14 }}>{consistencyText}</pre>}
        </section>
      </div>}

      {page === 'models' && <div>
        <div className="grid two">
          <section className="panel">
            <h2>◈ 选择目标模型版本（注册表）</h2>
            <p className="hint">列表聚焦常用目标：本地 Wan 2.2、LTX、MiniMax，以及在线 Gemini Omni、Kling。在线模型只提供提示词适配；Gemini Omni 和 Kling 不会在本机部署运行。点击模型可查看能力来源证据。</p>
            <div className="modelGrid">{models.map(m => <div key={m.id} className={'modelCard ' + (selectedModels.includes(m.id) ? 'on' : '')} style={{ opacity: m.verification_status === 'deprecated' ? 0.6 : 1 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input type="checkbox" checked={selectedModels.includes(m.id)} onChange={e => setSelectedModels(old => e.target.checked ? [...old, m.id] : old.filter(x => x !== m.id))} />
                <strong>{m.model_key}</strong>
              </label>
              <small>{m.version_label} · {m.provider}</small>
              <small>使用方式：{MODEL_USE_LABEL[m.support_level] || m.support_level}</small>
              <small>验证状态：{STATUS_LABEL[m.verification_status] || m.verification_status}{m.is_fictional_test_model ? '（虚构测试）' : ''}</small>
              <small>时长限制：{Array.isArray(m.constraints.durations_ms) ? m.constraints.durations_ms.map(x => Number(x) / 1000 + 's').join('/') : Array.isArray(m.constraints.duration_ms_range) ? `${Number(m.constraints.duration_ms_range[0]) / 1000}~${Number(m.constraints.duration_ms_range[1]) / 1000}s` : '未知 (null)'}</small>
              <button style={{ padding: '5px 8px', fontSize: 12 }} onClick={() => void showEvidence(m)}>查看证据与来源</button>
            </div>)}</div>
            <button className="primary" disabled={busy || !shots.length} onClick={compile}>✦ 生成适配草稿（后端编译）</button>
            <button disabled={busy || !shots.length || !selectedModels.length} onClick={() => void previewDryRun()} title="仅离线构造请求 JSON，绝不发起网络调用">🔍 预览 API 请求（Dry-run 不扣费）</button>
          </section>
          <section className="panel">
            <h2>模型提示词对照（{compiledItems.length} 条快照）</h2>
            {!compiledItems.length ? <p className="hint">请选择模型版本并点击「生成适配草稿」。已核实模型将使用专用适配器生成符合官方 API 结构的参数建议。</p> : compiledItems.map(cp => <div className="assetCard" style={{ marginBottom: 12 }} key={cp.id}>
              <div className="row space"><strong>{cp.model_label}</strong><span className="tag">{STATUS_LABEL[cp.verification_status] || cp.verification_status}</span></div>
              <small className="hint">适配器：{cp.adapter_used || 'generic'} · 模板 {cp.template_version || 'v1'}</small>
              <pre className="output" style={{ marginTop: 8, maxHeight: 140 }}>{cp.positive_prompt}</pre>
              {cp.warnings.length > 0 && <ul style={{ color: '#e0a43a', fontSize: 12, paddingLeft: 18 }}>{cp.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
              <small className="hint">参数建议：{JSON.stringify(cp.suggested_parameters).slice(0, 260)}</small>
            </div>)}
          </section>
        </div>
        {dryRunItems.length > 0 && <section className="panel" style={{ marginTop: 16 }}>
          <div className="row space"><h2>离线 Dry-run 请求预览（不会发送网络请求）</h2><button onClick={() => setDryRunItems([])}>收起</button></div>
          <p className="hint">以下仅为构造出的请求预览（默认展示前 5 个镜头），Header 中密钥均为占位符。CinePilot MVP 不会执行任何计费视频生成任务。</p>
          <pre className="output" style={{ maxHeight: 360 }}>{JSON.stringify(dryRunItems, null, 2)}</pre>
        </section>}
        {evidenceModel && <section className="panel" style={{ marginTop: 16 }}>
          <div className="row space"><h2>能力证据：{evidenceModel.provider}/{evidenceModel.model_key}</h2><button onClick={() => setEvidenceModel(null)}>关闭</button></div>
          <p className="hint">文档链接：{evidenceModel.documentation_url || '未提供'}（能力值保持 null 表示未知/未核实，绝不当作 false）</p>
          {evidenceItems.length === 0 ? <p className="hint">暂无证据记录</p> : evidenceItems.map(e => <div key={e.id} className="assetCard" style={{ marginBottom: 8 }}>
            <div className="row space"><strong>{e.capability_key}</strong><a href={e.source_url} target="_blank" rel="noreferrer" style={{ color: 'var(--accent)', fontSize: 12 }}>{e.source_url}</a></div>
            <p style={{ margin: '6px 0 0', fontSize: 13 }}>{e.notes}</p>
          </div>)}
        </section>}
      </div>}

      {page === 'comfyui' && <ComfyPanel api={api} project={project} shots={shots} confirmFn={confirmFn} onNotice={setNotice} />}
      {page === 'tela' && <TelaPanel api={api} project={project} shots={shots} confirmFn={confirmFn} onNotice={setNotice} />}
      {page === 'local_engines' && <LocalEnginesSettingsPanel api={api} onNotice={setNotice} onError={alertError} />}

      {page === 'export' && <>
      <MvRenderPanel api={api} project={project} shots={shots} onNotice={setNotice} />
      <section className="panel">
        <h2>⇩ 导出中心（正式 ExportBundle v1.0.0）</h2>
        <p className="hint">由后端生成版本化制作包：JSON 含 schema_version 与镜头/剧本/角色/场景/编译提示词快照，支持重新导入生成新项目（不覆盖现有项目）；CSV 带 UTF-8 BOM 并做公式注入防护；Markdown 标注模型版本与验证状态。</p>
        <div className="row">
          <button className="primary" disabled={!project || busy} onClick={() => void download('json')}>下载 JSON</button>
          <button disabled={!project || busy} onClick={() => void download('csv')}>下载 CSV 分镜表</button>
          <button disabled={!project || busy} onClick={() => void download('md')}>下载 Markdown 制作单</button>
        </div>
        <hr style={{ borderColor: 'var(--border-divider)', margin: '24px 0' }} />
        <h2>重新导入 JSON 制作包</h2>
        <input type="file" accept=".json,application/json" disabled={busy} onChange={e => { const f = e.target.files?.[0]; if (f) void importJson(f); }} />
      </section>
      </>}

{page === 'support' && <SupportServicesPanel api={api} onNotice={setNotice} />}

      {showFeedback && <div style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,.6)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 100 }} role="dialog" aria-modal="true" aria-label="提交试用反馈">
        <div className="panel" style={{ width: 'min(520px, 92vw)', maxHeight: '90vh', overflow: 'auto' }}>
          <div className="row space"><h2>💬 提交试用反馈</h2><button onClick={() => setShowFeedback(false)}>关闭</button></div>
          <p className="hint">反馈保存在本机 SQLite 数据库（不会自动上传到任何外部服务）。你可以随时导出 Markdown 汇总发给项目维护者。</p>
          <div className="grid two">
            <label className="field">反馈类型<select value={fbCategory} onChange={e => setFbCategory(e.target.value)}><option value="experience">使用体验</option><option value="bug">功能缺陷</option><option value="model_fit">模型适配</option><option value="suggestion">功能建议</option></select></label>
            <label className="field">评分（1～5）<input type="number" min={1} max={5} value={fbRating} onChange={e => setFbRating(Math.max(1, Math.min(5, Number(e.target.value))))} /></label>
          </div>
          <label className="field">标题（选填）<input value={fbTitle} maxLength={120} onChange={e => setFbTitle(e.target.value)} /></label>
          <label className="field">具体内容（必填）<textarea value={fbContent} onChange={e => setFbContent(e.target.value)} placeholder="哪个环节顺畅、哪个地方卡住了、期望怎么改进……" /></label>
          <label className="field">联系方式（选填，如微信/邮箱）<input value={fbContact} maxLength={120} onChange={e => setFbContact(e.target.value)} /></label>
          <div className="row">
            <button className="primary" disabled={busy} onClick={() => void submitFeedback()}>提交反馈</button>
            <button onClick={async () => {
              try {
                const headers: Record<string, string> = {}; const tok = getAuthToken?.(); if (tok) headers['Authorization'] = `Bearer ${tok}`;
                const res = await fetch(`${apiBase}/feedback/export`, { headers });
                const blob = await res.blob(); const url = URL.createObjectURL(blob);
                const a = document.createElement('a'); a.href = url; a.download = 'CinePilot试用反馈.md'; a.click();
                setTimeout(() => URL.revokeObjectURL(url), 1000);
              } catch (e) { alertError(e); }
            }}>下载反馈汇总 (.md)</button>
          </div>
        </div>
      </div>}
    </main>
  </div>;
}

function ProjectEdit({ project, onSaved, onError, api }: { project: Project; onSaved: (p: Project) => void; onError: (e: unknown) => void; api: ReturnType<typeof createApi> }) {
  const [pname, setPname] = useState(project.name);
  const [pratio, setPratio] = useState(project.aspect_ratio);
  return <div style={{ marginTop: 20, borderTop: '1px solid var(--border-divider)', paddingTop: 14 }}>
    <h2>修改当前项目：{project.name}</h2>
    <label className="field">名称<input value={pname} maxLength={80} onChange={e => setPname(e.target.value)} /></label>
    <label className="field">画幅<select value={pratio} onChange={e => setPratio(e.target.value)}><option>16:9</option><option>9:16</option><option>1:1</option></select></label>
    <button onClick={async () => { try { onSaved(await api<Project>(`/projects/${project.id}`, { method: 'PATCH', body: JSON.stringify({ name: pname.trim() || project.name, aspect_ratio: pratio }) })); } catch (e) { onError(e); } }}>保存项目修改</button>
  </div>;
}

function ShotInspector({ shot, characters, scenes, props, disabled, onSave, alertFn, api, setNotice }: {
  shot: Shot; characters: Character[]; scenes: Scene[]; props: Prop[]; disabled: boolean;
  onSave: (changes: Record<string, unknown>) => Promise<void>; alertFn: (msg: string) => void;
  api: ApiFn; setNotice: (msg: string) => void;
}) {
  const [name, setName] = useState(shot.name || '');
  const [duration, setDuration] = useState(shot.duration_ms / 1000);
  const [size, setSize] = useState(shot.shot_size);
  const [angle, setAngle] = useState(shot.camera_angle);
  const [motion, setMotion] = useState(shot.camera_motion);
  const [action, setAction] = useState(shot.action);
  const [sceneId, setSceneId] = useState(shot.scene_id || '');
  const [charIds, setCharIds] = useState<string[]>(shot.character_ids || []);
  const [propIds, setPropIds] = useState<string[]>(shot.prop_ids || []);
  const [purpose, setPurpose] = useState(shot.narrative_purpose);
  const submit = () => {
    if (!Number.isFinite(duration) || duration <= 0 || duration > 600) { alertFn('镜头时长必须在 0～600 秒之间'); return; }
    if (!name.trim()) { alertFn('镜头名称不能为空'); return; }
    if (!action.trim()) { alertFn('镜头描述不能为空'); return; }
    void onSave({ name: name.trim(), duration_ms: Math.round(duration * 1000), shot_size: size, camera_angle: angle, camera_motion: motion, action: action.trim(), scene_id: sceneId || null, character_ids: charIds, prop_ids: propIds, narrative_purpose: purpose, director_notes: '' });
  };
  return <>
    <label className="field fieldInline">镜头名称<input maxLength={80} value={name} onChange={e => setName(e.target.value)} /></label>
    <label className="field fieldInline">时长（秒）<input type="number" min="0.1" max="600" step="0.1" value={duration} onChange={e => setDuration(Number(e.target.value))} /></label>
    <label className="field fieldInline">场景<select value={sceneId} onChange={e => setSceneId(e.target.value)}><option value="">未指定场景</option>{scenes.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
    <div className="field fieldInline">引用角色（可多选）<div className="row" style={{ flex: '1 1 0', minWidth: 0 }}>{characters.length === 0 && <small className="hint">暂无角色，请先在「AI 导演 / 剧本」页的角色与场景中自动生成或手动添加</small>}{characters.map(c => <label key={c.id} style={{ fontSize: 12, whiteSpace: 'nowrap' }}><input type="checkbox" checked={charIds.includes(c.id)} onChange={e => setCharIds(old => e.target.checked ? [...old, c.id] : old.filter(x => x !== c.id))} /> {c.name}</label>)}</div></div>
    <div className="field fieldInline">引用道具（可多选）<div className="row" style={{ flex: '1 1 0', minWidth: 0 }}>{props.length === 0 && <small className="hint">暂无道具，请先在剧本页添加</small>}{props.map(p => <label key={p.id} style={{ fontSize: 12, whiteSpace: 'nowrap' }}><input type="checkbox" checked={propIds.includes(p.id)} onChange={e => setPropIds(old => e.target.checked ? [...old, p.id] : old.filter(x => x !== p.id))} /> {p.asset_code} · {p.name}</label>)}</div></div>
    <label className="field fieldInline">景别<select value={size} onChange={e => setSize(e.target.value)}><option value="extreme_wide">大远景</option><option value="wide">远景</option><option value="medium">中景</option><option value="close_up">特写</option><option value="extreme_close_up">大特写</option></select></label>
    <label className="field fieldInline">机位 / 角度<select value={angle} onChange={e => setAngle(e.target.value)}><option value="eye_level">平视</option><option value="low_angle">仰视</option><option value="high_angle">俯视</option><option value="overhead">顶视</option><option value="dutch">倾斜机位</option><option value="over_shoulder">过肩视角</option><option value="pov">第一人称主观视角</option><option value="worm_eye">极低仰拍</option><option value="profile">侧面视角</option><option value="three_quarter">斜侧四分之三视角</option></select></label>
    <label className="field fieldInline">运镜<select value={motion} onChange={e => setMotion(e.target.value)}><option value="static">固定</option><option value="dolly_in">缓慢推进</option><option value="dolly_out">拉远</option><option value="pan">横摇</option><option value="tilt">俯仰摇镜</option><option value="tracking">跟拍</option><option value="handheld">手持</option><option value="arc">环绕运镜</option><option value="crane_up">升降摇臂·上升</option><option value="crane_down">升降摇臂·下降</option><option value="whip_pan">甩镜快摇</option><option value="steadicam">斯坦尼康平滑移动</option></select></label>
    <label className="field">镜头描述（中文）
      <textarea aria-label="镜头描述" rows={3} value={action} onChange={e => setAction(e.target.value)} />
    </label>
    <label className="field fieldInline">叙事目的<input value={purpose} onChange={e => setPurpose(e.target.value)} /></label>
    <p className="hint">请先在左侧设置参考图、首帧或尾帧。保存时按当前图片类型生成视觉提示词，无图时按文生视频生成。更换图片后请重新保存并生成。</p>
    <button className="primary" disabled={disabled || !action.trim()} aria-busy={disabled} onClick={submit}>{disabled ? <><span className="workingSpinner" aria-hidden="true" />正在处理…</> : '保存并生成提示词'}</button>
    {shot.director_notes?.trim() && <label className="field" style={{ marginTop: 12 }}>已保存的视觉提示词
      <textarea rows={5} readOnly value={shot.director_notes} />
    </label>}
  </>;
}
