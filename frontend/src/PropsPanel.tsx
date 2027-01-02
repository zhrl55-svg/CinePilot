import React, { useEffect, useState } from 'react';
import type { ApiFn } from './api';
import type { AssetImage, Prop } from './types';
import { imageSizeError } from './imageLimits';
import { loadAssetImages } from './assetImages';

export function PropsPanel({ api, apiBase, getAuthToken, props, refresh, refreshShots, busy, onNotice, onError }: {
  api: ApiFn; apiBase: string; getAuthToken?: () => string; props: Prop[];
  refresh: (id: string) => Promise<unknown>; refreshShots: (id: string) => Promise<unknown>; busy: boolean;
  onNotice: (s: string) => void; onError: (e: unknown) => void;
}) {
  const [images, setImages] = useState<Record<string, AssetImage[]>>({});
  const [urls, setUrls] = useState<Record<string, string>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [working, setWorking] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    const objectUrls: string[] = [];
    void (async () => {
      const entries = await Promise.all(props.map(async p => [p.id, await loadAssetImages(api, 'prop', p.id)] as const));
      const previews = await Promise.all(entries.flatMap(([, list]) => list).map(async image => {
        const token = getAuthToken?.();
        const path = image.file_url.startsWith(`${apiBase}/`) ? image.file_url.slice(apiBase.length) : image.file_url;
        const response = await fetch(`${apiBase}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
        if (!response.ok) return [image.id, ''] as const;
        const url = URL.createObjectURL(await response.blob());
        if (!active) { URL.revokeObjectURL(url); return [image.id, ''] as const; }
        objectUrls.push(url);
        return [image.id, url] as const;
      }));
      if (active) { setImages(Object.fromEntries(entries)); setUrls(Object.fromEntries(previews)); }
    })().catch(onError);
    return () => { active = false; objectUrls.forEach(URL.revokeObjectURL); };
  }, [props, revision, api, apiBase, getAuthToken]);

  const run = async (work: () => Promise<void>) => {
    setWorking(true);
    try { await work(); } catch (e) { onError(e); } finally { setWorking(false); }
  };
  const prompt = (p: Prop) => drafts[p.id] ?? p.design.image_prompt_en ?? `Prop ID: ${p.asset_code}\nProp Name: ${p.name}\nDescription: ${p.description}\nReference Composition: single object, plain light gray background, soft even lighting\nNegative Constraints: no people, no text, no watermark`;
  const save = (p: Prop) => run(async () => {
    await api(`/props/${p.id}`, { method: 'PATCH', body: JSON.stringify({ design: { ...p.design, image_prompt_en: prompt(p) } }) });
    await refresh(p.project_id); onNotice('道具提示词已保存');
  });
  const upload = (p: Prop, file?: File) => { if (!file) return; void run(async () => {
    const sizeError = imageSizeError(file);
    if (sizeError) { onNotice(sizeError); return; }
    const body = new FormData(); body.append('image', file); body.append('prompt', prompt(p));
    const result = await api<{ injected_shots: number; skipped_limit: number }>(`/assets/prop/${p.id}/images`, { method: 'POST', body });
    setRevision(n => n + 1); await refreshShots(p.project_id);
    onNotice(`道具图片已导入并自动注入 ${result.injected_shots} 个分镜${result.skipped_limit ? `，${result.skipped_limit} 个分镜参考图已满` : ''}`);
  }); };
  const generate = (p: Prop) => run(async () => {
    const body = new FormData(); body.append('prompt', prompt(p)); body.append('confirm_local_gpu', 'true');
    const { job } = await api<{ job: { id: string; status: string; error_message?: string } }>(`/assets/prop/${p.id}/images/generate`, { method: 'POST', body });
    let status = job;
    for (let i = 0; i < 180 && !['succeeded', 'failed'].includes(status.status); i++) {
      await new Promise(resolve => setTimeout(resolve, 5000));
      status = (await api<{ job: typeof job }>(`/asset-image-jobs/${job.id}`)).job;
    }
    if (status.status === 'failed') throw new Error(status.error_message || '道具生图失败');
    if (status.status !== 'succeeded') throw new Error('道具生图仍在运行，请稍后刷新');
    setRevision(n => n + 1); onNotice('道具参考图已生成');
  });
  return <div style={{ marginTop: 10 }}>
    {!props.length && <p className="hint">暂无道具，可自动生成或在下方手动添加。</p>}
    {props.map(p => <div className="assetCard bibleAssetCard" key={p.id} style={{ marginBottom: 12 }}>
      <strong>{p.asset_code} · {p.name}</strong>
      <div className="assetPromptLayout">
        <div className="assetPromptImageColumn">{(images[p.id] || []).map(im => <div key={im.id} className="assetPromptImageItem">
          {urls[im.id] && <img src={urls[im.id]} alt={`${p.name}参考图`} />}
          <small>{im.source === 'local' ? '本地导入' : im.is_confirmed ? '已确认' : '候选图'}</small>
          <div className="assetImageActions">
            {im.source === 'comfyui' && !im.is_confirmed && <button className="assetActionButton" disabled={busy || working} onClick={() => void run(async () => {
              await api(`/asset-images/${im.id}/confirm`, { method: 'POST' }); setRevision(n => n + 1); await refreshShots(p.project_id); onNotice('道具图已注入关联镜头');
            })}>确认并注入对应分镜</button>}
            <button className="assetActionButton assetImageDeleteButton" disabled={busy || working} onClick={() => void run(async () => { await api(`/asset-images/${im.id}`, { method: 'DELETE' }); setRevision(n => n + 1); })}>删除图片</button>
          </div>
        </div>)}{!(images[p.id] || []).length && <div className="assetPromptImageEmpty"><small>尚无参考图片</small></div>}</div>
        <label className="field assetImagePromptField">道具生图提示词（英文）<textarea value={prompt(p)} onChange={e => setDrafts(v => ({ ...v, [p.id]: e.target.value }))} /></label>
        <div className="field"><span>道具说明</span><p>{p.description || '暂无说明'}</p><button disabled={busy || working} onClick={() => void save(p)}>保存提示词</button></div>
      </div>
      <div className="row bibleAssetActions">
        <button className="primary assetActionButton" disabled={busy || working} onClick={() => void generate(p)}>{working ? '处理中…' : 'ComfyUI 本地生图'}</button>
        <label className="assetActionButton assetImagePicker">导入本地图片<input className="assetImageFileInput" type="file" accept="image/png,image/jpeg,image/webp" disabled={busy || working} onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; upload(p, file); }} /></label>
        <button className="assetActionButton" disabled={busy || working} onClick={() => void run(async () => { await api(`/props/${p.id}`, { method: 'DELETE' }); await refresh(p.project_id); onNotice('道具已删除'); })}>删除道具</button>
      </div>
    </div>)}
  </div>;
}
