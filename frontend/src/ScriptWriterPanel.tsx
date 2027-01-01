import React, { useState } from 'react';
import type { ApiFn } from './api';

type AssistResponse = {
  ok: boolean; title: string; text: string; summary: string; used_llm: boolean; note: string;
};

const STYLE_IDEAS: Record<string, string[]> = {
  lyrics: ['辽阔治愈 · 故乡与自然', '温柔细腻 · 遗憾与释怀', '热烈昂扬 · 追梦与自由', '古风诗意 · 山水与月光'],
  script: ['雨夜悬疑 · 一次秘密交易', '温暖治愈 · 久别重逢', '科幻感 · 记忆与告别', '黑色幽默 · 小人物的误会'],
  advertisement: ['高级感 · 极简光影产品特写', '生活化 · 温暖治愈日常', '节奏快 · 运动活力与冲击力'],
  custom: ['浪漫奇幻', '现实主义', '诗意散文'],
};

export function ScriptWriterPanel({
  api, contentType, onApplyText, onNotice,
}: {
  api: ApiFn; contentType: string;
  onApplyText: (text: string, type: string) => void;
  onNotice: (msg: string) => void;
}) {
  const [genType, setGenType] = useState<string>(contentType || 'script');
  const [idea, setIdea] = useState('');
  const [busy, setBusy] = useState(false);
  const [lastResult, setLastResult] = useState<AssistResponse | null>(null);

  const runGenerate = async () => {
    if (!idea.trim()) { onNotice('请先输入你的想法或构思'); return; }
    setBusy(true);
    try {
      const r = await api<AssistResponse>('/script/assist', {
        method: 'POST',
        body: JSON.stringify({ mode: 'generate', content_type: genType, idea: idea.trim(), existing_text: '', instruction: '' }),
      });
      setLastResult(r);
      if (r.ok && r.text) {
        onApplyText(r.text, genType);
        onNotice(r.note || '文本已填入下方剧本框');
      } else {
        onNotice(r.note || '生成未成功，原内容未改动');
      }
    } catch (e) {
      onNotice('调用大模型失败：' + (e instanceof Error ? e.message : String(e)));
    } finally { setBusy(false); }
  };

  const suggestions = STYLE_IDEAS[genType] || [];

  return (
    <section className="panel scriptPanel" style={{ marginBottom: 16 }} aria-label="AI 编剧与作词">
      <div className="row space">
        <h2 style={{ margin: 0 }}>🪄 AI 编剧 / 作词工作台</h2>
        <span className="tag">按想法生成 · 结果填入下方剧本框</span>
      </div>
      <p className="hint">说出你的想法和构思，让大模型帮你创作故事或歌词；生成后自动填入下方「AI 导演 / 剧本输入」框中，可继续润色或直接生成分镜。</p>

      <div className="row" style={{ gap: 8, marginBottom: 10 }}>
        <span className="tag" style={{ padding: '8px 12px' }}>📝 按想法生成新作品</span>
        <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 'calc(14px * var(--font-scale))' }}>
          <span>作品类型</span>
          <select aria-label="编剧作品类型" value={genType} onChange={e => setGenType(e.target.value)} style={{ width: 'auto', minWidth: 170 }}>
            <option value="script">故事 / 剧情剧本</option>
            <option value="lyrics">歌词（用于 MV）</option>
            <option value="advertisement">广告短片脚本</option>
            <option value="custom">其他创意文本</option>
          </select>
        </label>
      </div>

      <label className="field">你的想法与构思（越具体越好：题材、主角、场景、情绪走向、想要的风格）
        <textarea aria-label="创作构思" rows={3} value={idea} onChange={e => setIdea(e.target.value)}
          placeholder={genType === 'lyrics'
            ? '例如：写一首关于草原和母亲的慢歌，从清晨第一缕阳光写到夕阳，表达辽阔、思念与温柔……'
            : '例如：深夜咖啡馆里，女侦探拿到了线人冒死带来的铁盒，刚走出店门就被人跟踪……'} />
      </label>

      {suggestions.length > 0 && <div className="row" style={{ gap: 6, marginBottom: 10 }}>
        <span className="hint">快捷灵感：</span>
        {suggestions.map(s => (
          <button key={s} type="button" style={{ padding: '4px 10px', fontSize: 12 }}
            onClick={() => setIdea(old => old ? old + '；' + s : s)}>{s}</button>
        ))}
      </div>}

      <div className="row" style={{ gap: 10, flexWrap: 'wrap' }}>
        <button type="button" className="primary" disabled={busy || !idea.trim()} onClick={() => void runGenerate()}>
          {busy ? '大模型正在创作中…' : '🪄 生成故事 / 歌词'}
        </button>
      </div>

      {lastResult && (
        <p className="hint" role="status" style={{ marginTop: 10, marginBottom: 0 }}>
          {lastResult.used_llm ? '🟢 ' : '🟡 '}{lastResult.note}
          {lastResult.title ? ` · 标题：《${lastResult.title}》` : ''}
          {lastResult.summary ? ` · ${lastResult.summary}` : ''}
        </p>
      )}
    </section>
  );
}

const OPTIMIZE_PRESETS: Record<string, string[]> = {
  lyrics: ['让意象更具体、更有画面感', '副歌更抓耳、情绪更强烈', '调整押韵，更朗朗上口', '整体改得更温柔克制'],
  script: ['对白更简短有张力', '增加一个出人意料的反转', '动作细节更具体、方便分镜', '压缩篇幅，节奏更紧凑'],
  advertisement: ['开头 3 秒更抓眼球', '突出产品卖点与质感', '结尾行动号召更有力'],
  custom: ['语言更精炼优美', '增强画面感与细节', '逻辑更顺畅自然'],
};

/** Inline bar rendered below the script textarea in ✦ AI 导演 / 剧本输入. */
export function ScriptOptimizeBar({ api, script, contentType, onApplyText, onNotice }: {
  api: ApiFn; script: string; contentType: string;
  onApplyText: (text: string, type: string) => void; onNotice: (msg: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [instruction, setInstruction] = useState('');
  const [busy, setBusy] = useState(false);

  const runOptimize = async () => {
    if (!script.trim()) { onNotice('剧本/歌词为空，请先输入或生成文本再优化'); return; }
    setBusy(true);
    try {
      const r = await api<AssistResponse>('/script/assist', {
        method: 'POST',
        body: JSON.stringify({
          mode: 'optimize', content_type: contentType,
          idea: '', existing_text: script, instruction: instruction.trim(),
        }),
      });
      if (r.ok && r.text) {
        onApplyText(r.text, contentType);
        onNotice(r.note || '优化已完成');
        setOpen(false);
        setInstruction('');
      } else {
        onNotice(r.note || '优化未成功，原文未改动');
      }
    } catch (e) {
      onNotice('调用大模型失败：' + (e instanceof Error ? e.message : String(e)));
    } finally { setBusy(false); }
  };

  if (!open) {
    return (
      <button type="button" disabled={!script.trim() || busy} onClick={() => setOpen(true)}
        title="调用大模型对上方文本框里的剧本/歌词进行润色或按你的要求改写（原文自动保存为历史修订）">
        ✨ 优化 / 润色现有文本
      </button>
    );
  }

  const presets = OPTIMIZE_PRESETS[contentType] || OPTIMIZE_PRESETS.custom;
  return (
    <div style={{ flexBasis: '100%', border: '1px solid var(--border-divider)', borderRadius: 8, padding: 12, marginTop: 4, background: 'var(--bg-inset)' }}>
      <div className="row space">
        <strong style={{ fontSize: 14 }}>✨ 优化 / 润色当前文本框内容（{script.length} 字）</strong>
        <button type="button" style={{ padding: '2px 8px', fontSize: 12 }} onClick={() => setOpen(false)} disabled={busy}>收起</button>
      </div>
      <label className="field" style={{ marginTop: 8 }}>优化要求（留空则自动做整体润色提升）
        <textarea aria-label="优化要求" rows={2} value={instruction} onChange={e => setInstruction(e.target.value)}
          placeholder="例如：保留主线，对话写得更简短有张力；或让歌词副歌更抓耳、多押韵……" />
      </label>
      <div className="row" style={{ gap: 6, marginBottom: 8 }}>
        {presets.map(s => <button key={s} type="button" style={{ padding: '3px 8px', fontSize: 12 }} onClick={() => setInstruction(s)}>{s}</button>)}
      </div>
      <div className="row">
        <button type="button" className="primary" disabled={busy || !script.trim()} onClick={() => void runOptimize()}>
          {busy ? <><span className="workingSpinner" aria-hidden="true" />正在优化文本…</> : '确认优化并替换上方文本'}
        </button>
        <span className="hint">原文已自动存入历史修订，可随时找回</span>
      </div>
    </div>
  );
}
