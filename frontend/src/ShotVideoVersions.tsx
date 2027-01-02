import React from 'react';

export type ShotVideo = {
  source: 'tela' | 'comfyui'; job_id: string; filename: string; download_url: string;
  created_at: number; stale?: boolean;
};
export type ShotMedia = {
  shot_id: string; status: 'ready' | 'stale' | 'missing'; video: ShotVideo | null;
  video_versions?: ShotVideo[]; has_adopted_video?: boolean;
};

export function videoKey(video: ShotVideo): string {
  return JSON.stringify([video.source, video.job_id, video.filename]);
}

export function ShotVideoVersions({ media, previewKey, onPreview, onAdopt, busy }: {
  media: ShotMedia; previewKey: string; onPreview: (key: string) => void;
  onAdopt: (video: ShotVideo | null) => void; busy: boolean;
}) {
  const versions = media.video_versions || [];
  if (!versions.length) return null;
  const adoptedKey = media.video ? videoKey(media.video) : '';
  const index = Math.max(0, versions.findIndex(v => videoKey(v) === (previewKey || adoptedKey)));
  const current = versions[index];
  const currentKey = videoKey(current);
  return <div className="shotVideoVersions">
    <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
      <strong>视频版本 {index + 1} / {versions.length}</strong>
      <button type="button" disabled={index === 0} onClick={() => onPreview(videoKey(versions[index - 1]))}>上一版</button>
      <button type="button" disabled={index === versions.length - 1} onClick={() => onPreview(videoKey(versions[index + 1]))}>下一版</button>
      {currentKey === adoptedKey && <span className="tag">{media.has_adopted_video ? '采用版本' : '默认最新'}</span>}
    </div>
    <div className="row" style={{ flexWrap: 'wrap', gap: 8, marginTop: 8 }}>
      <select aria-label="预览视频版本" value={currentKey} onChange={e => onPreview(e.target.value)} style={{ flex: 1, minWidth: 140 }}>
        {versions.map((v, i) => <option key={videoKey(v)} value={videoKey(v)}>
          第 {versions.length - i} 版 · {v.source === 'tela' ? 'tela' : 'ComfyUI'} · {v.filename}{videoKey(v) === adoptedKey ? ' · 采用' : ''}{v.stale ? ' · 旧提示词' : ''}
        </option>)}
      </select>
      <button type="button" className="primary" disabled={busy || (currentKey === adoptedKey && !!media.has_adopted_video)}
        onClick={() => onAdopt(current)}>设为采用版本</button>
      {media.has_adopted_video && <button type="button" disabled={busy} onClick={() => onAdopt(null)}>恢复自动采用最新</button>}
    </div>
  </div>;
}
