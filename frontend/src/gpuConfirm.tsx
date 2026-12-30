import React, { useCallback, useEffect, useRef, useState } from 'react';

type PendingAsk = { message: string; allowSkip: boolean; resolve: (ok: boolean) => void };

export function useGpuConfirm(storageKey: string, fallbackConfirm?: (msg: string) => boolean) {
  const [skipped, setSkipped] = useState(() => {
    try { return localStorage.getItem(storageKey) === '1'; } catch { return false; }
  });
  const [pending, setPending] = useState<PendingAsk | null>(null);
  const [dontAsk, setDontAsk] = useState(false);
  const skippedRef = useRef(skipped);
  skippedRef.current = skipped;

  const setSkipPersisted = useCallback((v: boolean) => {
    setSkipped(v);
    try { if (v) localStorage.setItem(storageKey, '1'); else localStorage.removeItem(storageKey); } catch { /* storage unavailable */ }
  }, [storageKey]);

  const askGpuConfirm = useCallback((message: string, allowSkip = true): Promise<boolean> => {
    // Safety rule: cloud billing node warnings (allowSkip=false) are NEVER skipped.
    if (allowSkip && skippedRef.current) return Promise.resolve(true);
    setDontAsk(false);
    return new Promise<boolean>(resolve => {
      setPending({ message, allowSkip, resolve });
    });
  }, []);

  const settle = useCallback((ok: boolean) => {
    setPending(p => {
      if (p && ok && p.allowSkip && dontAsk) setSkipPersisted(true);
      p?.resolve(ok);
      return null;
    });
  }, [dontAsk, setSkipPersisted]);

  const modal = pending ? (
    <div role="dialog" aria-modal="true" aria-label="提交生成确认" style={{
      position: 'fixed', inset: 0, zIndex: 1000, background: 'rgba(0,0,0,0.55)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 20,
    }} onKeyDown={e => { if (e.key === 'Escape') settle(false); }}>
      <div className="panel" style={{ maxWidth: 560, width: '100%', background: 'var(--bg-panel)' }}>
        <h3 style={{ marginTop: 0 }}>{pending.allowSkip ? '确认提交本地视频生成？' : '⚠️ 高危扣费风险确认'}</h3>
        <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.6, fontSize: 14 }}>{pending.message}</div>
        {pending.allowSkip ? (
          <label className="hint" style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 14, cursor: 'pointer' }}>
            <input type="checkbox" checked={dontAsk} onChange={e => setDontAsk(e.target.checked)} aria-label="不再提醒" />
            不再提醒（之后点提交直接开始本地生成，可在按钮旁随时恢复提醒）
          </label>
        ) : (
          <p className="hint" style={{ marginTop: 14 }}>云端计费节点涉及真实扣费，每次提交都需要单独确认，不提供「不再提醒」。</p>
        )}
        <div className="row" style={{ marginTop: 18, justifyContent: 'flex-end', gap: 10 }}>
          <button type="button" onClick={() => settle(false)}>取消</button>
          <button type="button" className="primary" onClick={() => settle(true)} autoFocus>确认提交</button>
        </div>
      </div>
    </div>
  ) : null;

  return {
    skipped, askGpuConfirm, modal, fallbackConfirm,
    restoreReminders: () => setSkipPersisted(false),
    useFallback: fallbackConfirm ? async (msg: string) => { const ok = fallbackConfirm(msg); return ok; } : undefined,
  };
}
