import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import type { Shot, ShotReferenceImage, RefRole } from './types';

const ROLE_OPTIONS: { value: RefRole; label: string }[] = [
  { value: 'reference', label: '参考图' },
  { value: 'first_frame', label: '首帧' },
  { value: 'last_frame', label: '尾帧' },
];
const ACCEPT = 'image/png,image/jpeg,image/webp';
const MAX_PER_SHOT = 9;

export function ShotReferencePanel({ api, apiBase = '/api/v1', getAuthToken, shot, disabled, onNotice, onChanged, onThumbsChange, confirmFn = (m: string) => window.confirm(m) }: {
  api: ApiFn; apiBase?: string; getAuthToken?: () => string; shot: Shot; disabled?: boolean;
  onNotice: (msg: string) => void; onChanged?: (items: ShotReferenceImage[]) => void;
  onThumbsChange?: (thumbs: Record<string, string>, items: ShotReferenceImage[]) => void;
  confirmFn?: (msg: string) => boolean;
}) {
  const [items, setItems] = useState<ShotReferenceImage[]>([]);
  const [thumbs, setThumbs] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [uploadRole, setUploadRole] = useState<RefRole>('reference');
  const [localPath, setLocalPath] = useState('');
  const [dragOver, setDragOver] = useState(false);
  const [previewId, setPreviewId] = useState<string | null>(null);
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

  useEffect(() => { lastNotifiedRef.current = null; setItems([]); setPreviewId(null); void load(); }, [load]);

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

  const uploadFiles = async (files: File[]) => {
    const imgs = files.filter(f => /^image\/(png|jpeg|webp)$/.test(f.type) || /\.(png|jpe?g|webp)$/i.test(f.name));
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
      if (ok) onNotice(`已为该镜头添加 ${ok} 张参考图${imgs.length > room ? `（超出上限，忽略 ${imgs.length - room} 张）` : ''}`);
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
    } catch (e) { onNotice('导入失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  const patch = async (id: string, body: Record<string, unknown>) => {
    setBusy(true);
    try {
      const r = await api<{ items: ShotReferenceImage[] }>(`/reference-images/${id}`, { method: 'PATCH', body: JSON.stringify(body) });
      apply(r.items);
    } catch (e) { onNotice('更新参考图失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  const remove = async (it: ShotReferenceImage) => {
    if (!confirmFn(`确定删除参考图「${it.original_name}」吗？`)) return;
    setBusy(true);
    try {
      await api(`/reference-images/${it.id}`, { method: 'DELETE' });
      if (urlsRef.current[it.id]) { URL.revokeObjectURL?.(urlsRef.current[it.id]); delete urlsRef.current[it.id]; }
      await load();
    } catch (e) { onNotice('删除失败：' + (e instanceof Error ? e.message : String(e))); } finally { setBusy(false); }
  };

  const off = disabled || busy;
  const preview = items.find(i => i.id === previewId);

  return (
    <div className="panel insetBox" style={{ marginTop: 14 }} aria-label="镜头参考图">
      <div className="row space">
        <h2>🖼 镜头参考图（{items.length}/{MAX_PER_SHOT}）</h2>
        <span className="hint">每个镜头可挂一张或多张</span>
      </div>
      <p className="hint">有「首帧」或「尾帧」时 tela 自动走首尾帧锁定（FL2VA）；只有普通参考图时自动走 Ref2VA。把图片拖进下方虚线框也可直接添加。</p>

      {items.length === 0
        ? <p className="hint" style={{ marginBottom: 10 }}>该镜头还没有参考图，可在下方点击「＋ 选择图片」添加。</p>
        : <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(118px, 1fr))', gap: 10, marginBottom: 10 }}>
          {items.map((it, idx) => <div key={it.id} className="assetCard" style={{ padding: 6 }} data-testid="ref-card">
            <button type="button" onClick={() => setPreviewId(previewId === it.id ? null : it.id)} title="点击放大"
              style={{ padding: 0, border: 'none', background: 'transparent', width: '100%', cursor: 'zoom-in' }}>
              {thumbs[it.id]
                ? <img src={thumbs[it.id]} alt={it.original_name} style={{ width: '100%', aspectRatio: '16 / 10', objectFit: 'cover', borderRadius: 6 }} />
                : <div className="assetIcon" style={{ aspectRatio: '16 / 10', display: 'grid', placeItems: 'center' }}>🖼</div>}
            </button>
            <small style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={it.original_name}>#{idx + 1} {it.original_name}</small>
            <select value={it.role} disabled={off} aria-label={`参考图 ${idx + 1} 角色`} onChange={e => void patch(it.id, { role: e.target.value })} style={{ width: '100%', marginTop: 4 }}>
              {ROLE_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            <div className="row" style={{ marginTop: 4, gap: 4 }}>
              <button type="button" disabled={off || idx === 0} onClick={() => void patch(it.id, { order_index: idx - 1 })} title="前移">←</button>
              <button type="button" disabled={off || idx === items.length - 1} onClick={() => void patch(it.id, { order_index: idx + 1 })} title="后移">→</button>
              <button type="button" disabled={off} onClick={() => void remove(it)} title="删除">✕</button>
            </div>
          </div>)}
        </div>}

      {preview && thumbs[preview.id] && <div style={{ marginBottom: 10 }}>
        <img src={thumbs[preview.id]} alt={preview.original_name} style={{ width: '100%', maxHeight: 360, objectFit: 'contain', borderRadius: 8, background: 'var(--bg-inset)' }} />
        <div className="hint">{preview.original_name} · {preview.role_label} · {(preview.size_bytes / 1024).toFixed(0)} KB</div>
      </div>}

      <div
        className={'refDrop' + (dragOver ? ' on' : '')}
        onDragOver={e => { e.preventDefault(); setDragOver(true); }}
        onDragLeave={() => setDragOver(false)}
        onDrop={e => { e.preventDefault(); setDragOver(false); if (!off) void uploadFiles(Array.from(e.dataTransfer.files)); }}
        style={{ border: '1px dashed var(--border-divider)', borderRadius: 8, padding: 10, background: dragOver ? 'var(--bg-inset)' : undefined }}
      >
        <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, margin: 0, fontSize: 'calc(16px * var(--font-scale))', fontWeight: 600 }}>
            <span>新图片作为</span>
            <select value={uploadRole} onChange={e => setUploadRole(e.target.value as RefRole)} aria-label="新参考图角色" disabled={off}
              style={{ width: 'auto', minWidth: 104, height: 42, margin: 0 }}>
              {ROLE_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>
          <button type="button" className="primary" style={{ height: 42, margin: 0 }} disabled={off || items.length >= MAX_PER_SHOT} onClick={() => fileInput.current?.click()}>＋ 选择图片（可多选）</button>
          <span className="hint">或把图片拖到这里</span>
          <input ref={fileInput} type="file" accept={ACCEPT} multiple hidden aria-label="上传参考图"
            onChange={e => { const fs = Array.from(e.target.files || []); e.target.value = ''; void uploadFiles(fs); }} />
        </div>
        <div className="row" style={{ marginTop: 8, gap: 8 }}>
          <input value={localPath} onChange={e => setLocalPath(e.target.value)} placeholder="或粘贴本机图片路径，如 D:/素材/主角.png" aria-label="本机参考图路径" style={{ flex: 1 }} disabled={off} />
          <button type="button" disabled={off || !localPath.trim()} onClick={() => void importLocal()}>导入</button>
        </div>
      </div>
    </div>
  );
}
