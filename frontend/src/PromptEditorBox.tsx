import React, { useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import { browserTranslateAvailability, hasBrowserTranslator, translateWithBrowser } from './browserTranslate';

/** Reusable bilingual prompt editor: English prompt source + Chinese translation below (two-way sync). */
function isJsonWrappedText(s: string): boolean {
  const t = (s || '').trim();
  return t.startsWith('{') && t.endsWith('}') && /"type"\s*:\s*"json_object"/.test(t);
}

export function PromptEditorBox({ api, shotId, actionText, compileUrl, onPromptChange, persistKey, onSaveToShot, revision, initialVisual }: {
  api: ApiFn; shotId: string; actionText: string; compileUrl: string;
  initialVisual?: string;
  onPromptChange: (en: string) => void;
  persistKey?: string;
  revision?: number;
  onSaveToShot?: (en: string, cn: string) => Promise<void> | void;
}) {
  const [en, setEn] = useState('');
  const [cn, setCn] = useState('');
  const [busyDir, setBusyDir] = useState<'en2cn' | 'cn2en' | null>(null);
  const [engineLabel, setEngineLabel] = useState('');
  const [dlProgress, setDlProgress] = useState<number | null>(null);
  // Track whether browser translation is offered as fallback (non-null once LLM fallback is seen)
  const [browserOffer, setBrowserOffer] = useState<'available' | 'downloadable' | 'downloading' | null>(null);
  const lastEnRef = useRef('');
  const lastCnRef = useRef('');
  const enTimer = useRef<number | undefined>(undefined);
  const cnTimer = useRef<number | undefined>(undefined);
  const seqEn = useRef(0);
  const seqCn = useRef(0);
  // Track which side the user is actively editing to avoid feedback loops.
  const editing = useRef<'en' | 'cn' | null>(null);
  const isEditingSide = (side: 'en' | 'cn') => (editing.current as string | null) === side;
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'dirty'>('idle');
  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'missing' | 'error'>('loading');
  const [reloadCount, setReloadCount] = useState(0);
  const hydratedKey = useRef('');
  // Draft key version: bump so auto-loaded drafts from older prompt templates are not reused as input
  // v3: H3 Ref2VA prompt format aligned with official guide (v2 drafts held the older bloated template)
  const cacheKey = persistKey || (shotId ? (revision == null
    ? `cinepilot_prompt_draft:${shotId}:${compileUrl}:v3`
    : `cinepilot_prompt_draft:${shotId}:${compileUrl}:v4:${revision}`) : '');

  const readCache = (key: string): { en: string; cn: string } | null => {
    if (!key) return null;
    try { const raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : null; } catch { return null; }
  };
  const writeCache = (e: string, c: string) => {
    if (!cacheKey) return;
    try { localStorage.setItem(cacheKey, JSON.stringify({ en: e, cn: c })); } catch { /* ignore */ }
  };

  useEffect(() => () => { window.clearTimeout(enTimer.current); window.clearTimeout(cnTimer.current); }, []);

  const tryBrowser = async (text: string, dir: 'en2cn' | 'cn2en'): Promise<string | null> => {
    if (!hasBrowserTranslator()) return null;
    const out = await translateWithBrowser(text, dir, {
      onProgress: pct => setDlProgress(pct),
    });
    setDlProgress(null);
    if (out) {
      setEngineLabel(dir === 'en2cn' ? '浏览器本地翻译（无需大模型）' : '已由浏览器本地翻译回英文');
      setBrowserOffer(null);
    }
    return out;
  };

  const refreshOffer = async () => {
    if (!hasBrowserTranslator()) { setBrowserOffer(null); return; }
    const a = await browserTranslateAvailability('en2cn');
    setBrowserOffer(a === 'available' || a === 'downloadable' || a === 'downloading' ? a : null);
  };

  const enToCn = async (english: string) => {
    if (!english.trim()) { setCn(''); return; }
    lastEnRef.current = english;
    const seq = ++seqCn.current;
    setBusyDir('en2cn');
    try {
      const r = await api<{ chinese: string; used_llm?: boolean }>('/prompts/translate', { method: 'POST', body: JSON.stringify({ text: english, direction: 'en2cn' }) });
      if (seq !== seqCn.current || isEditingSide('cn')) return;
      if (r.chinese && r.chinese === english.trim()) {
        setCn(r.chinese);
        setEngineLabel('原文已是中文');
        setBrowserOffer(null);
        return;
      }
      if (r.used_llm !== false && r.chinese) {
        setCn(r.chinese);
        setEngineLabel('大模型翻译');
        setBrowserOffer(null);
        return;
      }
      // LLM 未接入或失败 → 浏览器本地语言包已就绪则直接用；未下载则先用词组映射并提示可下载
      const avail = hasBrowserTranslator() ? await browserTranslateAvailability('en2cn') : 'unsupported';
      if (avail === 'available') {
        const b = await tryBrowser(english, 'en2cn');
        if (seq !== seqCn.current || isEditingSide('cn')) return;
        if (b) { setCn(b); return; }
      }
      if (seq !== seqCn.current || isEditingSide('cn')) return;
      if (r.chinese) setCn(r.chinese);
      setEngineLabel('本地词组映射（未接入大模型）');
      void refreshOffer();
    } catch (e) {
      if (seq === seqCn.current) {
        setEngineLabel('自动翻译失败（' + (e instanceof Error ? e.message : String(e)).slice(0, 80) + '），点击中文输入框可重试');
        void refreshOffer();
      }
    } finally {
      if (seq === seqCn.current) setBusyDir(null);
    }
  };

  const cnToEn = async (chinese: string) => {
    if (!chinese.trim()) return;
    lastCnRef.current = chinese;
    const seq = ++seqEn.current;
    setBusyDir('cn2en');
    try {
      const r = await api<{ english: string; used_llm?: boolean }>('/prompts/translate', { method: 'POST', body: JSON.stringify({ text: chinese, direction: 'cn2en' }) });
      if (seq !== seqEn.current || isEditingSide('en')) return;
      if (r.used_llm !== false && r.english) {
        setEn(r.english);
        onPromptChange(r.english);
        setEngineLabel('大模型翻译');
        setBrowserOffer(null);
        return;
      }
      const avail = hasBrowserTranslator() ? await browserTranslateAvailability('cn2en') : 'unsupported';
      const b = avail === 'available' ? await tryBrowser(chinese, 'cn2en') : null;
      if (seq !== seqEn.current || isEditingSide('en')) return;
      const finalEn = b || r.english;
      if (finalEn) {
        setEn(finalEn);
        onPromptChange(finalEn);
      }
      if (!b) {
        setEngineLabel('本地词组映射（未接入大模型）');
        void refreshOffer();
      }
    } catch { /* ignore */ } finally {
      if (seq === seqEn.current) setBusyDir(null);
    }
  };

  // Load compiled English prompt from backend, then translate it into Chinese below.
  useEffect(() => {
    if (!shotId) return;
    editing.current = null;
    seqEn.current += 1;
    seqCn.current += 1;
    window.clearTimeout(enTimer.current);
    window.clearTimeout(cnTimer.current);
    let alive = true;
    const cached = readCache(cacheKey);
    hydratedKey.current = '';
    setLoadState('loading');
    // Show the saved visual text immediately while the engine-specific prompt loads.
    const visual = (initialVisual || '').trim();
    const usableVisual = visual.length >= 40 && visual.split(/\s+/).length >= 8 && !/[\u3400-\u9fff]/.test(visual);
    const preview = cached?.en || (usableVisual ? visual : '');
    setEn(preview);
    setCn(cached?.cn && !isJsonWrappedText(cached.cn) ? cached.cn : '');
    if (preview) onPromptChange(preview);
    (async () => {
      try {
        const r = await api<{ prompt: string; has_visual_en: boolean }>(compileUrl);
        if (!alive) return;
        if (editing.current) { setLoadState('ready'); return; }
        if (r.has_visual_en === false) {
          setEn('');
          setCn('');
          onPromptChange('');
          setSaveState('idle');
          setLoadState('missing');
          return;
        }
        setLoadState('ready');
        if (cached && cached.en) {
          setEn(cached.en);
          lastEnRef.current = cached.en;
          onPromptChange(cached.en);
          setSaveState('saved');
          // A draft saved while translation was still running has an empty/broken Chinese side:
          // restore the English text and translate it now instead of leaving the Chinese box blank.
          if (cached.cn && !isJsonWrappedText(cached.cn)) {
            setCn(cached.cn);
          } else {
            void enToCn(cached.en);
          }
          return;
        }
        const text = r.prompt || '';
        setEn(text);
        onPromptChange(text);
        setSaveState('idle');
        void enToCn(text);
      } catch {
        if (alive) {
          setLoadState('error');
          const text = cached?.en || (usableVisual ? visual : '');
          setEn(text);
          if (cached?.cn && !isJsonWrappedText(cached.cn)) setCn(cached.cn);
          onPromptChange(text);
          if (!cached?.cn || isJsonWrappedText(cached.cn)) void enToCn(text);
        }
      } finally {
        if (alive) hydratedKey.current = cacheKey;
      }
    })();
    return () => { alive = false; };
  }, [compileUrl, shotId, api, cacheKey, initialVisual, reloadCount]);

  // Persist in-progress draft to localStorage when either side changes
  useEffect(() => {
    if (!shotId || hydratedKey.current !== cacheKey) return;
    if (en || cn) writeCache(en, cn);
  }, [en, cn, shotId, cacheKey]);

  const onEnChange = (v: string) => {
    editing.current = 'en';
    setEn(v);
    writeCache(v, cn);
    onPromptChange(v);
    setSaveState('dirty');
    window.clearTimeout(enTimer.current);
    enTimer.current = window.setTimeout(() => { void enToCn(v); }, 1200);
  };

  const onCnChange = (v: string) => {
    editing.current = 'cn';
    setCn(v);
    writeCache(en, v);
    setSaveState('dirty');
    window.clearTimeout(cnTimer.current);
    cnTimer.current = window.setTimeout(() => { void cnToEn(v); }, 900);
  };

  const onBlur = () => {
    // Flush pending debounced translation on blur instead of dropping it
    window.clearTimeout(enTimer.current);
    window.clearTimeout(cnTimer.current);
    if (editing.current === 'cn' && cn.trim() && cn !== lastCnRef.current) {
      void cnToEn(cn);
    } else if (editing.current === 'en' && en.trim() && en !== lastEnRef.current) {
      void enToCn(en);
    }
    editing.current = null;
  };

  const handleSaveToShot = async () => {
    setSaveState('saving');
    try {
      // Flush any pending CN->EN sync before saving so we persist the latest text
      let latestEn = en;
      if (editing.current === 'cn' && cn.trim() && cn !== lastCnRef.current) {
        window.clearTimeout(cnTimer.current);
        editing.current = null;
        const r = await api<{ english?: string }>('/prompts/translate', { method: 'POST', body: JSON.stringify({ text: cn, direction: 'cn2en' }) }).catch(() => ({ english: '' }));
        if (r.english) { latestEn = r.english; setEn(r.english); onPromptChange(r.english); }
      }
      editing.current = null;
      if (onSaveToShot) await onSaveToShot(latestEn, cn);
      writeCache(latestEn, cn);
      setSaveState('saved');
    } catch { setSaveState('dirty'); }
  };

  const resetToCompiled = async () => {
    window.clearTimeout(enTimer.current);
    window.clearTimeout(cnTimer.current);
    if (cacheKey) { try { localStorage.removeItem(cacheKey); } catch { /* ignore */ } }
    editing.current = null;
    const r = await api<{ prompt: string }>(compileUrl).catch(() => ({ prompt: '' }));
    const text = r.prompt || '';
    setEn(text);
    onPromptChange(text);
    setSaveState('idle');
    void enToCn(text);
  };

  // Reference images were analyzed / described → cards and compiled prompt changed; reload compiled prompt.
  useEffect(() => {
    const handler = (ev: Event) => {
      const detail = (ev as CustomEvent<{ shotId?: string }>).detail;
      if (detail?.shotId && detail.shotId === shotId) void resetToCompiled();
    };
    window.addEventListener('cinepilot:vision-updated', handler);
    return () => window.removeEventListener('cinepilot:vision-updated', handler);
  }, [shotId, compileUrl]);

  const manualBrowserDownload = async () => {
    setBusyDir('en2cn');
    setDlProgress(0);
    try {
      const b = await tryBrowser(lastEnRef.current || en || 'Wide cinematic shot.', 'en2cn');
      if (b) {
        setCn(b);
      }
      if ((lastCnRef.current || cn).trim()) {
        await tryBrowser(lastCnRef.current || cn, 'cn2en');
      }
      if (!b) setEngineLabel('浏览器语言包下载未完成（可在 Chrome 设置中检查网络/稍后重试）');
    } finally {
      setBusyDir(null);
      setDlProgress(null);
      void refreshOffer();
    }
  };

  return (
    <>
      {loadState === 'loading' && <p className="hint" role="status">正在加载当前镜头的生成提示词…</p>}
      {loadState === 'missing' && <p className="hint" role="status">此镜头尚未保存英文视觉提示词。请在分镜编辑器中点击「保存并生成提示词」。{actionText && <> 镜头描述：{actionText}</>}</p>}
      {loadState === 'error' && <p className="hint" role="alert">生成提示词加载失败，当前显示已保存的文本（如有）。 <button type="button" onClick={() => setReloadCount(n => n + 1)}>重新加载</button></p>}
      <label className="field" style={{ marginTop: 8 }}>
        {en.includes('subject_definitions:')
          ? '英文提示词（后端自动编译的镜头英文视觉提示 + 角色/场景卡英文设定，可直接修改）'
          : '英文提示词（后端自动编译的镜头英文视觉提示与角色/场景卡英文设定，可直接修改）'}
        <textarea aria-label="生成英文提示词" rows={en.includes('subject_definitions:') ? 16 : 6} value={en}
          onChange={e => onEnChange(e.target.value)} onBlur={onBlur} />
      </label>
      <label className="field" style={{ marginBottom: 6 }}>
        中文提示词（上方英文的中文翻译{buysLabel(busyDir)}；修改中文也会同步翻译回上方英文）
        <textarea aria-label="生成中文提示词" rows={en.includes('subject_definitions:') ? 10 : 4} value={cn}
          placeholder={busyDir === 'en2cn' ? '正在翻译英文提示词，请稍候…' : '暂无中文译文：点击此处会自动翻译上方英文'}
          onFocus={() => { if (!cn.trim() && en.trim() && !busyDir) void enToCn(en); }}
          onChange={e => onCnChange(e.target.value)} onBlur={onBlur} />
      </label>
      {(engineLabel || browserOffer || onSaveToShot) && <div className="hint" style={{ marginTop: -2, marginBottom: 8, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        {engineLabel && <span style={{ color: 'var(--accent, #7c6cff)' }}>翻译来源：{engineLabel}</span>}
        {dlProgress !== null && dlProgress < 100 && <span>正在下载浏览器本地翻译语言包… {dlProgress}%</span>}
        {browserOffer && dlProgress === null && <button type="button" style={{ fontSize: 'calc(12px * var(--font-scale))' }} onClick={() => void manualBrowserDownload()}>
          {browserOffer === 'available' ? '🌐 使用浏览器本地翻译' : '⬇ 下载/启用浏览器本地翻译语言包（免费离线）'}
        </button>}
        <div className="row" style={{ gap: 8, marginLeft: browserOffer || dlProgress !== null ? 'auto' : 0 }}>
          <span style={{ color: saveState === 'dirty' ? '#f0a63c' : '#3ed9c5', fontSize: 'calc(12px * var(--font-scale))' }}>
            {saveState === 'dirty' ? '● 有未保存修改（会自动暂存在本机）' : saveState === 'saved' ? '✓ 已保存（切换镜头不丢失）' : saveState === 'saving' ? '保存中…' : ''}
          </span>
          {onSaveToShot && <button type="button" className="primary" style={{ padding: '4px 12px', fontSize: 'calc(12px * var(--font-scale))' }} disabled={saveState === 'saving'} onClick={() => void handleSaveToShot()}>💾 修改后保存提示词到镜头</button>}
          <button type="button" style={{ padding: '4px 10px', fontSize: 'calc(12px * var(--font-scale))' }} title="清除本机暂存并重新拉取后端默认编译提示词" onClick={() => void resetToCompiled()}>↺ 恢复默认编译</button>
        </div>
      </div>}
    </>
  );
}

function buysLabel(d: 'en2cn' | 'cn2en' | null): string {
  if (d === 'en2cn') return ' · 正在翻译英文…';
  if (d === 'cn2en') return ' · 正在同步到英文…';
  return '';
}
