import React, { useCallback, useEffect, useState } from 'react';
import type { ApiFn } from './api';

type EngineInfo = {
  online: boolean; vram_loaded?: boolean; jobs_in_progress?: number; jobs_queued?: number;
  vram_free_mb?: number | null; vram_total_mb?: number | null; busy?: boolean;
};
type GpuState = { tela: EngineInfo; comfyui: EngineInfo };

export function GpuStatusBar({ api, onNotice, extra, children }: {
  api: ApiFn; onNotice: (msg: string) => void;
  extra?: React.ReactNode; children?: React.ReactNode;
}) {
  const [st, setSt] = useState<GpuState | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try { setSt(await api<GpuState>('/gpu/status')); } catch { /* ignore */ }
  }, [api]);

  useEffect(() => {
    void refresh();
    const t = setInterval(() => { void refresh(); }, 12000);
    return () => clearInterval(t);
  }, [refresh]);

  const free = async (engine: 'tela' | 'comfyui' | 'all') => {
    setBusy(true);
    try {
      const r = await api<{ actions: { engine: string; ok: boolean; message: string }[]; status: GpuState }>('/gpu/free', {
        method: 'POST', body: JSON.stringify({ engine }),
      });
      setSt(r.status);
      onNotice('显存释放：' + r.actions.map(a => a.message).join('；') + '（未停止任何进程）');
    } catch (e) {
      onNotice('释放显存失败：' + (e instanceof Error ? e.message : String(e)));
    } finally { setBusy(false); }
  };

  const chip = (label: string, e?: EngineInfo) => {
    if (!e?.online) return <span className="tag" style={{ background: 'rgba(120,120,140,0.2)' }}>{label}：离线</span>;
    if (e.busy) return <span className="tag" style={{ background: 'rgba(217,119,6,0.25)', color: '#fbbf24' }}>{label}：生成中（{e.jobs_in_progress}）</span>;
    if (e.vram_loaded) return <span className="tag" style={{ background: 'rgba(217,119,6,0.25)', color: '#fbbf24' }}>{label}：驻留显存</span>;
    return <span className="tag" style={{ background: 'rgba(46,139,87,0.25)', color: '#86efac' }}>{label}：在线·空闲</span>;
  };

  return (
    <div className="panel" style={{ marginBottom: 10, padding: '8px 14px' }}>
      <div className="row space" style={{ flexWrap: 'wrap', gap: 8 }}>
        <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center', flex: '1 1 auto', minWidth: 0 }}>
          <strong style={{ fontSize: 14 }}>🖥 GPU 显存协调</strong>
          {chip('tela H3', st?.tela)}
          {chip('ComfyUI', st?.comfyui)}
          {st?.comfyui?.online && st?.comfyui.vram_total_mb && st?.comfyui.vram_free_mb != null && (
            <span className="hint">可用显存 {Math.round(st.comfyui.vram_free_mb / 1024 * 10) / 10} / {Math.round(st.comfyui.vram_total_mb / 1024 * 10) / 10} GB</span>
          )}
          {extra}
        </div>
        <div className="row" style={{ gap: 6, flex: '0 0 auto' }}>
          <button type="button" style={{ padding: '6px 10px', fontSize: 12 }} disabled={busy} onClick={() => void free('all')}>释放空闲显存</button>
          <button type="button" style={{ padding: '6px 10px', fontSize: 12 }} onClick={() => void refresh()}>刷新显存</button>
        </div>
      </div>
      {children}
    </div>
  );
}
