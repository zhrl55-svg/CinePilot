import React, { useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';

/** Reusable bilingual prompt editor: backend-compiled English above, Chinese below with auto-sync. */
export function PromptEditorBox({ api, shotId, actionText, compileUrl, onPromptChange }: {
  api: ApiFn; shotId: string; actionText: string; compileUrl: string;
  onPromptChange: (en: string) => void;
}) {
  const [en, setEn] = useState('');
  const [cn, setCn] = useState(actionText);
  const [syncing, setSyncing] = useState(false);
  const timerRef = useRef<number | undefined>(undefined);
  const seqRef = useRef(0);
  const editedRef = useRef(false);

  useEffect(() => { setCn(actionText); }, [shotId, actionText]);

  useEffect(() => {
    if (!shotId) return;
    editedRef.current = false;
    let alive = true;
    api<{ prompt: string; cn: string }>(compileUrl)
      .then(r => {
        if (!alive || editedRef.current) return;
        setEn(r.prompt || '');
        if (r.cn) setCn(r.cn);
        onPromptChange(r.prompt || '');
      })
      .catch(() => { if (alive) setEn(actionText); });
    return () => { alive = false; };
  }, [compileUrl, api]);

  useEffect(() => () => window.clearTimeout(timerRef.current), []);

  const translateCn = async (text: string) => {
    if (!text.trim()) return;
    const seq = ++seqRef.current;
    setSyncing(true);
    try {
      const r = await api<{ english: string }>('/prompts/translate', { method: 'POST', body: JSON.stringify({ text: text.trim() }) });
      if (seq === seqRef.current && r.english) {
        setEn(r.english);
        onPromptChange(r.english);
      }
    } catch { /* ignore */ } finally {
      if (seq === seqRef.current) setSyncing(false);
    }
  };

  const onCnInput = (v: string) => {
    editedRef.current = true;
    setCn(v);
    window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => { void translateCn(v); }, 850);
  };

  return (
    <>
      <label className="field" style={{ marginTop: 8 }}>
        {en.includes('subject_definitions:')
          ? '英文提示词（已自动填入后端编译的镜头英文视觉提示 + 角色/场景英文设定，可直接编辑）'
          : '英文提示词（已自动填入后端编译的英文视觉提示与角色/场景设定，可直接编辑）'}
        <textarea aria-label="生成英文提示词" rows={en.includes('subject_definitions:') ? 6 : 4} value={en}
          onChange={e => { editedRef.current = true; setEn(e.target.value); onPromptChange(e.target.value); }} />
      </label>
      <label className="field" style={{ marginBottom: 6 }}>
        中文提示词（修改后自动同步上方英文提示词{syncing ? ' · 正在同步…' : ''}）
        <textarea aria-label="生成中文提示词" rows={2} value={cn} onChange={e => onCnInput(e.target.value)} />
      </label>
    </>
  );
}
