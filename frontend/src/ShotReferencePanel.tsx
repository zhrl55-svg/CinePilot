import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import type { Shot, ShotReferenceImage, RefRole } from './types';
import { imageSizeError } from './imageLimits';

const ROLE_OPTIONS: { value: RefRole; label: string }[] = [
  { value: 'reference', label: '参考图' },
  { value: 'first_frame', label: '首帧' },
  { value: 'last_frame', label: '尾帧' },
];
const ACCEPT = 'image/png,image/jpeg,image/webp';
const MAX_PER_SHOT = 9;
export const REF_DRAG_MIME = 'application/x-cinepilot-refs';

// Module-level record so drop targets can know drag validity during dragover (dataTransfer data is protected then)
let activeRefDrag: { fromShotId: string; refIds: string[] } | null = null;
export function getActiveRefDrag() { return activeRefDrag; }

export function ShotReferencePanel({ api, apiBase = '/api/v1', getAuthToken, shot, disabled, shots = [], onNotice, onChanged, onThumbsChange, onMoveToShot, confirmFn = (m: string) => window.confirm(m) }: {
  api: ApiFn; apiBase?: string; getAuthToken?: () => string; shot: Shot; disabled?: boolean; shots?: Shot[];
  onNotice: (msg: string) => void; onChanged?: (items: ShotReferenceImage[]) => void;
  onThumbsChange?: (thumbs: Record<string, string>, items: ShotReferenceImage[]) => void;
  onMoveToShot?: (refIds: string[], targetShotId: string, mode?: 'move' | 'copy') => Promise<void>;
  confirmFn?: (msg: string) => boolean;
}) {
  const [items, setItems] = useState<ShotReferenceImage[]>([]);
  const [thumbs, setThumbs] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [uploadRole, setUploadRole] = useState<RefRole>('reference');
  const [localPath, setLocalPath] = useState('');
  const [dragOver, setDragOver] = useState(false);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [targetShotId, setTargetShotId] = useState('');
  const [analyzing, setAnalyzing] = useState(false);
  const autoAnalyzeSigRef = useRef('');
  const [replaceTargetId, setReplaceTargetId] = useState<string | null>(null);
  const replaceInput = useRef<HTMLInputElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const urlsRef = useRef<Record<string, string>>({});

  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;
  // Only notify parent when count for this shot actually changes, to avoid re-render loops.
  const lastNotifiedRef = useRef<number | null>(null);

  const apply = useCallback((next: ShotReferenceImage[]) => {
    setItems(next);
    if (lastNotifiedRef.current !== next.length) {
      lastNotifiedRef.current = next.length;
      onChangedRef.current?.(next);
    }
  }, []);

  const load = useCallback(async () => {
    try {
      const r = await api<{ items: ShotReferenceImage[] }>(`/shots/${shot.id}/reference-images`);
      apply(r.items);
    } catch { setItems([]); }
  }, [api, shot.id, apply]);

  useEffect(() => { lastNotifiedRef.current = null; setItems([]); setPreviewId(null); setSelectedIds(new Set()); void load(); }, [load]);

  // Reload when images were moved/copied into this shot from outside (e.g. dropped onto left shot list)
  useEffect(() => {
    const handler = (ev: Event) => {
      const detail = (ev as CustomEvent<{ shotId?: string }>).detail;
      if (!detail?.shotId || detail.shotId === shot.id) void load();
    };
    window.addEventListener('cinepilot:refs-moved', handler);
    return () => window.removeEventListener('cinepilot:refs-moved', handler);
  }, [shot.id, load]);

  // Fetch thumbnails as blobs so they also work when Bearer auth is enabled.
  const onThumbsRef = useRef(onThumbsChange);
  onThumbsRef.current = onThumbsChange;

  useEffect(() => {
    let cancelled = false;
    const missing = items.filter(i => !urlsRef.current[i.id]);
    const publish = (t: Record<string, string>) => { setThumbs(t); onThumbsRef.current?.(t, items); };
    if (!missing.length) { publish({ ...urlsRef.current }); return; }
    (async () => {
      for (const it of missing) {
        try {
          const headers: Record<string, string> = {};
          const tok = getAuthToken?.();
          if (tok) headers['Authorization'] = `Bearer ${tok}`;
          const res = await fetch(`${apiBase}/reference-images/${it.id}/file`, { headers });
          if (!res.ok) continue;
          urlsRef.current[it.id] = URL.createObjectURL(await res.blob());
        } catch { /* thumbnail is optional */ }
      }
      if (!cancelled) publish({ ...urlsRef.current });
    })();
    return () => { cancelled = true; };
  }, [items, apiBase, getAuthToken]);

  useEffect(() => () => { Object.values(urlsRef.current).forEach(u => URL.revokeObjectURL?.(u)); }, []);

  const notifyPromptRefresh = (cardsUpdated = false) => {
    window.dispatchEvent(new CustomEvent('cinepilot:vision-updated', { detail: { shotId: shot.id, cardsUpdated } }));
  };

  const uploadFiles = async (files: File[]) => {
    const supported = files.filter(f => /^image\/(png|jpeg|webp)$/.test(f.type) || /\.(png|jpe?g|webp)$/i.test(f.name));
    const imgs = supported.filter(f => !imageSizeError(f));
    const oversized = supported.length - imgs.length;
    if (oversized && !imgs.length) { onNotice('单张图片不能超过 25 MiB'); return; }
    if (!imgs.length) { onNotice('只支持 PNG / JPG / WEBP 图片'); return; }
    const room = MAX_PER_SHOT - items.length;
    if (room <= 0) { onNotice(`每个镜头最多 ${MAX_PER_SHOT} 张参考图`); return; }
    setBusy(true);
    let ok = 0;
    try {
      for (const f of imgs.slice(0, room)) {
        try {
          await api(`/shots/${shot.id}/reference-images?filename=${encodeURIComponent(f.name)}&role=${ok === 0 ? uploadRole : 'reference'}`, {
            method: 'POST', body: f, headers: { 'Content-Type': f.type || 'application/octet-stream' },
          });
          ok += 1;
        } catch (e) {
          onNotice(`「${f.name}」上传失败：${e instanceof Error ? e.message : String(e)}`);
        }
      }
      await load();
      if (ok) {
        onNotice(`已为该镜头添加 ${ok} 张参考图${imgs.length > room ? `（超出上限，忽略 ${imgs.length - room} 张）` : ''}${oversized ? `，跳过 ${oversized} 张超出 25 MiB 的图片` : ''}`);
        void runAnalyze(false, true);
      }
    } finally { setBusy(false); }
  };

  const importLocal = async () => {
    const p = localPath.trim();
    if (!p) return;
    setBusy(true);
    try {
      await api(`/shots/${shot.id}/reference-images/import-local`, { method: 'POST', body: JSON.stringify({ file_path: p, role: uploadRole }) });
      setLocalPath('');
      await load();
      onNotice('已从本机路径导入参考图');
      void runAnalyze(false, true);
    } catch (e) { onNotice('导入失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  const patch = async (id: string, body: Record<string, unknown>) => {
    setBusy(true);
    try {
      const r = await api<{ items: ShotReferenceImage[] }>(`/reference-images/${id}`, { method: 'PATCH', body: JSON.stringify(body) });
      apply(r.items);
      notifyPromptRefresh();
    } catch (e) { onNotice('更新参考图失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  const remove = async (it: ShotReferenceImage) => {
    if (!confirmFn(`确定删除参考图「${it.original_name}」吗？`)) return;
    setBusy(true);
    try {
      await api(`/reference-images/${it.id}`, { method: 'DELETE' });
      if (urlsRef.current[it.id]) { URL.revokeObjectURL?.(urlsRef.current[it.id]); delete urlsRef.current[it.id]; }
      await load();
      notifyPromptRefresh();
    } catch (e) { onNotice('删除失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  const replaceImage = async (id: string, f: File) => {
    const sizeError = imageSizeError(f);
    if (sizeError) { onNotice(sizeError); return; }
    if (!/^image\/(png|jpeg|webp)$/.test(f.type) && !/\.(png|jpe?g|webp)$/i.test(f.name)) { onNotice('只支持 PNG / JPG / WEBP 图片'); return; }
    setBusy(true);
    try {
      await api(`/reference-images/${id}/replace?filename=${encodeURIComponent(f.name)}`, {
        method: 'POST', body: f, headers: { 'Content-Type': f.type || 'application/octet-stream' },
      });
      if (urlsRef.current[id]) { URL.revokeObjectURL?.(urlsRef.current[id]); delete urlsRef.current[id]; }
      await load();
      onNotice('已替换参考图，正在按新图片识别描述并更新角色/场景与提示词…');
      // 新图片没有识图缓存 → 清掉去重标记后立即识别，完成后会刷新提示词编辑器
      autoAnalyzeSigRef.current = '';
      void runAnalyze(false, false);
    } catch (e) { onNotice('替换图片失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  type AnalyzeResp = {
    items: ShotReferenceImage[]; analyzed: number; skipped?: number; failed?: number; remaining?: number;
    vision_available?: boolean; message?: string; errors?: string[]; cards_updated?: boolean;
  };

  const analyzeRunningRef = useRef(false);
  const runAnalyze = async (force = false, silent = false): Promise<void> => {
    if (analyzeRunningRef.current) return;
    analyzeRunningRef.current = true;
    setAnalyzing(true);
    try {
      let last: AnalyzeResp | null = null;
      // 后端每次最多识别 6 张，如还有剩余（remaining > 0）继续请求
      for (let i = 0; i < 2; i++) {
        const r = await api<AnalyzeResp>(`/shots/${shot.id}/reference-images/analyze`, {
          method: 'POST', body: JSON.stringify({ force }),
        });
        last = r;
        apply(r.items || []);
        if (r.vision_available === false) {
          if (!silent) onNotice(r.message || '未配置支持视觉的大语言模型，无法识别图片描述');
          notifyPromptRefresh();
          return;
        }
        if (!r.remaining) break;
      }
      if (!last) return;
      if ((last.analyzed || 0) > 0) {
        onNotice(last.cards_updated
          ? `已识别 ${last.analyzed} 张图片描述：角色/场景卡与提示词已同步更新`
          : `已识别 ${last.analyzed} 张图片描述：提示词已按图片内容更新`);
        notifyPromptRefresh(!!last.cards_updated);
      } else {
        if (!silent && (last.failed || 0) > 0) {
          onNotice('图片描述识别失败：' + (last.errors?.[0] || '视觉模型未返回有效结果'));
        }
        notifyPromptRefresh();
      }
    } catch (e) {
      if (!silent) onNotice('识别图片描述失败：' + (e instanceof Error ? e.message : String(e)));
      notifyPromptRefresh();
    } finally { analyzeRunningRef.current = false; setAnalyzing(false); }
  };

  const analyzeOne = async (id: string): Promise<void> => {
    setAnalyzing(true);
    try {
      const r = await api<{ item?: ShotReferenceImage; status?: string; vision_available?: boolean; message?: string; error?: string; cards_updated?: boolean }>(
        `/reference-images/${id}/analyze`, { method: 'POST' },
      );
      if (r.vision_available === false) { onNotice(r.message || '未配置支持视觉的大语言模型，无法识别图片描述'); return; }
      await load();
      if (r.status === 'analyzed') {
        onNotice(r.cards_updated
          ? '已重新识别图片描述：角色/场景卡与提示词已同步更新'
          : '已重新识别图片描述：提示词已按图片内容更新');
        window.dispatchEvent(new CustomEvent('cinepilot:vision-updated', { detail: { shotId: shot.id, cardsUpdated: !!r.cards_updated } }));
      } else if (r.error) {
        onNotice('识别失败：' + r.error);
      }
    } catch (e) { onNotice('识别失败：' + (e instanceof Error ? e.message : String(e))); } finally { setAnalyzing(false); }
  };

  // Auto-describe images that have no vision description yet (silently; only once per set of missing ids)
  useEffect(() => {
    const missing = items.filter(i => !i.vision).map(i => i.id).sort().join(',');
    if (!missing) return;
    const sig = `${shot.id}:${missing}`;
    if (autoAnalyzeSigRef.current === sig) return;
    autoAnalyzeSigRef.current = sig;
    void runAnalyze(false, true);
  }, [items, shot.id]);

  const toggleSelect = (id: string) => {
    setSelectedIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const moveSelected = async (dstShotId: string, refIds?: string[], mode: 'move' | 'copy' = 'move') => {
    const verb = mode === 'copy' ? '复制' : '移动';
    const ids = refIds || Array.from(selectedIds);
    if (!ids.length || !dstShotId || dstShotId === shot.id) {
      if (dstShotId === shot.id) onNotice(`目标镜头是当前镜头，无需${verb}`);
      return;
    }
    if (onMoveToShot) {
      setBusy(true);
      try {
        await onMoveToShot(ids, dstShotId, mode);
        setSelectedIds(new Set());
        await load();
        notifyPromptRefresh();
        window.dispatchEvent(new CustomEvent('cinepilot:refs-moved', { detail: { shotId: dstShotId } }));
      } catch (e) {
        onNotice(`${verb}参考图失败：` + (e instanceof Error ? e.message : String(e)));
      } finally { setBusy(false); }
      return;
    }
    setBusy(true);
    try {
      await api(`/shots/${shot.id}/reference-images/move`, { method: 'POST', body: JSON.stringify({ ref_ids: ids, target_shot_id: dstShotId, mode }) });
      setSelectedIds(new Set());
      await load();
      notifyPromptRefresh();
      window.dispatchEvent(new CustomEvent('cinepilot:refs-moved', { detail: { shotId: dstShotId } }));
      onNotice(`已把 ${ids.length} 张参考图${verb}到目标镜头`);
    } catch (e) {
      onNotice(`${verb}参考图失败：` + (e instanceof Error ? e.message : String(e)));
    } finally { setBusy(false); }
  };

  const onCardDragStart = (e: React.DragEvent, it: ShotReferenceImage) => {
    const ids = selectedIds.has(it.id) && selectedIds.size > 1 ? Array.from(selectedIds) : [it.id];
    activeRefDrag = { fromShotId: shot.id, refIds: ids };
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData(REF_DRAG_MIME, JSON.stringify(activeRefDrag));
    e.dataTransfer.setData('text/plain', ids.join(','));
  };

  const onCardDragEnd = () => { activeRefDrag = null; };

  const off = disabled || busy;
  const preview = items.find(i => i.id === previewId);
  const otherShots = shots.filter(s => s.id !== shot.id);
  const iconBtnStyle: React.CSSProperties = { padding: '0 0', width: 24, height: 22, minWidth: 0, fontSize: 11, lineHeight: '22px', borderRadius: 4, flex: '1 1 0' };

  return (
    <div className="panel insetBox" style={{ marginTop: 14 }} aria-label="镜头参考图">
      <div className="row space">
        <h2>🖼 镜头参考图（{items.length}/{MAX_PER_SHOT}）</h2>
        {selectedIds.size > 0 && <span className="hint" style={{ color: 'var(--accent)' }}>已勾选 {selectedIds.size} 张 · 可拖到左侧镜头列表</span>}
      </div>
      <p className="hint">有「首帧」或「尾帧」时 tela 自动走首尾帧锁定（FL2VA）；只有普通参考图时自动走 Ref2VA。勾选图片后可用下拉框复制到其他镜头，或直接拖到左侧镜头列表移动。</p>

      {items.length === 0
        ? <p className="hint" style={{ marginBottom: 10 }}>该镜头还没有参考图，可在下方点击「＋ 选择图片」添加。</p>
        : <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(118px, 1fr))', gap: 10, marginBottom: 10 }}>
          {items.map((it, idx) => {
            const isSel = selectedIds.has(it.id);
            return <div key={it.id} className="assetCard" data-testid="ref-card" draggable
              onDragStart={e => onCardDragStart(e, it)} onDragEnd={onCardDragEnd}
              style={{ padding: 6, cursor: 'grab', border: isSel ? '2px solid #38a8ff' : undefined, background: isSel ? 'rgba(56, 168, 255, 0.12)' : undefined }}>
              <div style={{ position: 'relative' }}>
                <button type="button" onClick={() => setPreviewId(previewId === it.id ? null : it.id)} title="点击放大"
                  style={{ padding: 0, border: 'none', background: 'transparent', width: '100%', cursor: 'zoom-in' }}>
                  {thumbs[it.id]
                    ? <img src={thumbs[it.id]} alt={it.original_name} loading="lazy" decoding="async" style={{ width: '100%', aspectRatio: '16 / 10', objectFit: 'cover', borderRadius: 6 }} draggable={false} />
                    : <div className="assetIcon" style={{ aspectRatio: '16 / 10', display: 'grid', placeItems: 'center' }}>🖼</div>}
                </button>
                <label title="勾选后可批量拖动到其他镜头" style={{ position: 'absolute', top: 4, left: 4, background: 'rgba(0,0,0,0.65)', borderRadius: 4, padding: '2px 4px', display: 'flex', alignItems: 'center', cursor: 'pointer' }}>
                  <input type="checkbox" aria-label={`选择参考图 ${idx + 1}`} checked={isSel} onChange={() => toggleSelect(it.id)} style={{ margin: 0, width: 15, height: 15 }} />
                </label>
              </div>
              <small style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={it.original_name}>#{idx + 1} {it.original_name}</small>
              {it.vision_summary && (
                <div title={it.vision_description || it.vision_summary}
                  style={{ marginTop: 4, fontSize: 11, lineHeight: 1.35, color: 'var(--text-muted, #888)', display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                  {it.vision_summary}
                </div>
              )}
              <select value={it.role} disabled={off} aria-label={`参考图 ${idx + 1} 角色`} onChange={e => void patch(it.id, { role: e.target.value })}
                style={{ width: '100%', marginTop: 4, height: 'auto', minHeight: 26, padding: '2px 6px', fontSize: 'calc(12px * var(--font-scale))', lineHeight: 1.4 }}>
                {ROLE_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
              <div className="row" style={{ marginTop: 4, gap: 4, flexWrap: 'nowrap', justifyContent: 'space-between' }}>
                <button type="button" style={iconBtnStyle} disabled={off || idx === 0} onClick={() => void patch(it.id, { order_index: idx - 1 })} title="前移">←</button>
                <button type="button" style={iconBtnStyle} disabled={off || idx === items.length - 1} onClick={() => void patch(it.id, { order_index: idx + 1 })} title="后移">→</button>
                <button type="button" style={iconBtnStyle} disabled={off || analyzing} onClick={() => { setReplaceTargetId(it.id); replaceInput.current?.click(); }} title="替换图片（保留角色与顺序，自动重新识别描述）">🔁</button>
                <button type="button" style={iconBtnStyle} disabled={off || analyzing} onClick={() => void analyzeOne(it.id)} title="重新识别图片描述">🔍</button>
                <button type="button" style={iconBtnStyle} disabled={off} onClick={() => void remove(it)} title="删除">✕</button>
              </div>
            </div>;
          })}
        </div>}

      {items.length > 0 && (
        <div className="row" style={{ marginBottom: 10, gap: 8, flexWrap: 'wrap', alignItems: 'center', fontSize: 'calc(12.5px * var(--font-scale))' }}>
          <button type="button" style={{ padding: '2px 8px', fontSize: 'inherit' }} onClick={() => setSelectedIds(new Set(items.map(i => i.id)))}>全选</button>
          <button type="button" style={{ padding: '2px 8px', fontSize: 'inherit' }} disabled={selectedIds.size === 0} onClick={() => setSelectedIds(new Set())}>清空选择</button>
          <button type="button" style={{ padding: '2px 8px', fontSize: 'inherit' }} disabled={off || analyzing}
            onClick={() => void runAnalyze(items.some(i => !i.vision), false)}
            title="用视觉大模型识别参考图/首尾帧内容，按图片描述更新角色、场景与提示词">
            {analyzing ? '⏳ 识别中…' : '🔍 识别图片描述'}
          </button>
          {selectedIds.size > 0 && otherShots.length > 0 && <>
            <span className="hint">勾选 {selectedIds.size} 张 →</span>
            <select aria-label="复制到目标镜头" value={targetShotId} onChange={e => setTargetShotId(e.target.value)}
              style={{ width: 'auto', minWidth: 240, maxWidth: '100%', height: 'auto', padding: '5px 8px', fontSize: 'calc(12.5px * var(--font-scale))', lineHeight: 1.4 }}>
              <option value="">选择目标镜头…</option>
              {otherShots.map(s => {
                const idxInProj = shots.findIndex(x => x.id === s.id);
                return <option key={s.id} value={s.id}>S{String(idxInProj + 1).padStart(3, '0')}：{s.action.slice(0, 22)}</option>;
              })}
            </select>
            <button type="button" className="primary" style={{ padding: '2px 10px', fontSize: 'inherit' }} disabled={!targetShotId || off} onClick={() => void moveSelected(targetShotId, undefined, 'copy')}>复制过去</button>
          </>}
        </div>
      )}

      {preview && thumbs[preview.id] && <div style={{ marginBottom: 10 }}>
        <img src={thumbs[preview.id]} alt={preview.original_name} decoding="async" style={{ width: '100%', maxHeight: 360, objectFit: 'contain', borderRadius: 8, background: 'var(--bg-inset)' }} />
        <div className="hint">{preview.original_name} · {preview.role_label} · {(preview.size_bytes / 1024).toFixed(0)} KB</div>
      </div>}

      <div
        className={'refDrop' + (dragOver ? ' on' : '')}
        onDragOver={e => { e.preventDefault(); setDragOver(true); }}
        onDragLeave={() => setDragOver(false)}
        onDrop={e => {
          e.preventDefault();
          setDragOver(false);
          const rawRef = e.dataTransfer.getData(REF_DRAG_MIME);
          if (rawRef) {
            try {
              const parsed = JSON.parse(rawRef) as { fromShotId: string; refIds: string[] };
              if (parsed.fromShotId && parsed.fromShotId !== shot.id && parsed.refIds?.length) {
                void moveSelected(shot.id, parsed.refIds);
              }
            } catch { /* ignore malformed internal drag */ }
            return;
          }
          if (!off) void uploadFiles(Array.from(e.dataTransfer.files));
        }}
        style={{ border: '1px dashed var(--border-divider)', borderRadius: 8, padding: 10, background: dragOver ? 'var(--bg-inset)' : undefined }}
      >
        <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, margin: 0, fontSize: 'calc(16px * var(--font-scale))', fontWeight: 600 }}>
            <span>新图片作为</span>
            <select value={uploadRole} onChange={e => setUploadRole(e.target.value as RefRole)} aria-label="新参考图角色" disabled={off}
              style={{ width: 'auto', minWidth: 104, height: 'auto', minHeight: 36, margin: 0, padding: '4px 8px', fontSize: 'calc(14px * var(--font-scale))', lineHeight: 1.4 }}>
              {ROLE_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>
          <button type="button" className="primary" style={{ height: 42, margin: 0 }} disabled={off || items.length >= MAX_PER_SHOT} onClick={() => fileInput.current?.click()}>＋ 选择图片（可多选）</button>
          <span className="hint">或把图片拖到这里</span>
          <input ref={fileInput} type="file" accept={ACCEPT} multiple hidden aria-label="上传参考图"
            onChange={e => { const fs = Array.from(e.target.files || []); e.target.value = ''; void uploadFiles(fs); }} />
          <input ref={replaceInput} type="file" accept={ACCEPT} hidden aria-label="替换参考图"
            onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; const id = replaceTargetId; setReplaceTargetId(null); if (f && id) void replaceImage(id, f); }} />
        </div>
        <div className="row" style={{ marginTop: 8, gap: 8 }}>
          <input value={localPath} onChange={e => setLocalPath(e.target.value)} placeholder="或粘贴本机图片路径，如 D:/素材/主角.png" aria-label="本机参考图路径" style={{ flex: 1 }} disabled={off} />
          <button type="button" disabled={off || !localPath.trim()} onClick={() => void importLocal()}>导入</button>
        </div>
      </div>
    </div>
  );
}
