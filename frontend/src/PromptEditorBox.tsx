import React, { useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';

/** Reusable bilingual prompt editor: English prompt source + Chinese translation below (two-way sync). */
export function PromptEditorBox({ api, shotId, actionText, compileUrl, onPromptChange }: {
  api: ApiFn; shotId: string; actionText: string; compileUrl: string;
  onPromptChange: (en: string) => void;
}) {
  const [en, setEn] = useState('');
  const [cn, setCn] = useState('');
  const [busyDir, setBusyDir] = useState<'en2cn' | 'cn2en' | null>(null);
  const enTimer = useRef<number | undefined>(undefined);
  const cnTimer = useRef<number | undefined>(undefined);
  const seqEn = useRef(0);
  const seqCn = useRef(0);
  // Track which side the user is actively editing to avoid feedback loops.
  const editing = useRef<'en' | 'cn' | null>(null);

  useEffect(() => () => { window.clearTimeout(enTimer.current); window.clearTimeout(cnTimer.current); }, []);

  const enToCn = async (english: string) => {
    if (!english.trim()) { setCn(''); return; }
    const seq = ++seqCn.current;
    setBusyDir('en2cn');
    try {
      const r = await api<{ chinese: string }>('/prompts/translate', { method: 'POST', body: JSON.stringify({ text: english, direction: 'en2cn' }) });
      if (seq === seqCn.current && r.chinese && editing.current !== 'cn') setCn(r.chinese);
    } catch { /* ignore */ } finally {
      if (seq === seqCn.current) setBusyDir(null);
    }
  };

  const cnToEn = async (chinese: string) => {
    if (!chinese.trim()) return;
    const seq = ++seqEn.current;
    setBusyDir('cn2en');
    try {
      const r = await api<{ english: string }>('/prompts/translate', { method: 'POST', body: JSON.stringify({ text: chinese, direction: 'cn2en' }) });
      if (seq === seqEn.current && r.english && editing.current !== 'en') {
        setEn(r.english);
        onPromptChange(r.english);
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
    (async () => {
      try {
        const r = await api<{ prompt: string }>(compileUrl);
        if (!alive || editing.current) return;
        const text = r.prompt || actionText;
        setEn(text);
        onPromptChange(text);
        void enToCn(text);
      } catch {
        if (alive) {
          setEn(actionText);
          onPromptChange(actionText);
          void enToCn(actionText);
        }
      }
    })();
    return () => { alive = false; };
  }, [compileUrl, shotId, api]);

  const onEnChange = (v: string) => {
    editing.current = 'en';
    setEn(v);
    onPromptChange(v);
    window.clearTimeout(enTimer.current);
    enTimer.current = window.setTimeout(() => { void enToCn(v); }, 1200);
  };

  const onCnChange = (v: string) => {
    editing.current = 'cn';
    setCn(v);
    window.clearTimeout(cnTimer.current);
    cnTimer.current = window.setTimeout(() => { void cnToEn(v); }, 900);
  };

  const onBlur = () => {
    window.clearTimeout(enTimer.current);
    window.clearTimeout(cnTimer.current);
    editing.current = null;
  };

  return (
    <>
      <label className="field" style={{ marginTop: 8 }}>
        {en.includes('subject_definitions:')
          ? '英文提示词（后端自动编译的镜头英文视觉提示 + 角色/场景卡英文设定，可直接修改）'
          : '英文提示词（后端自动编译的镜头英文视觉提示与角色/场景卡英文设定，可直接修改）'}
        <textarea aria-label="生成英文提示词" rows={en.includes('subject_definitions:') ? 6 : 4} value={en}
          onChange={e => onEnChange(e.target.value)} onBlur={onBlur} />
      </label>
      <label className="field" style={{ marginBottom: 6 }}>
        中文提示词（上方英文的中文翻译{buysLabel(busyDir)}；修改中文也会同步翻译回上方英文）
        <textarea aria-label="生成中文提示词" rows={en.includes('subject_definitions:') ? 6 : 2} value={cn}
          onChange={e => onCnChange(e.target.value)} onBlur={onBlur} />
      </label>
    </>
  );
}

function buysLabel(d: 'en2cn' | 'cn2en' | null): string {
  if (d === 'en2cn') return ' · 正在翻译英文…';
  if (d === 'cn2en') return ' · 正在同步到英文…';
  return '';
}
