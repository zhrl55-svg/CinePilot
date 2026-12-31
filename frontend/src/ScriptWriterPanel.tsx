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

const OPTIMIZE_PRESETS: Record<string, string[]> = {
  lyrics: ['让意象更具体、更有画面感', '副歌更抓耳、情绪更强烈', '调整押韵，更朗朗上口', '整体改得更温柔克制'],
  script: ['对白更简短有张力', '增加一个出人意料的反转', '动作细节更具体、方便分镜', '压缩篇幅，节奏更紧凑'],
  advertisement: ['开头 3 秒更抓眼球', '突出产品卖点与质感', '结尾行动号召更有力'],
  custom: ['语言更精炼优美', '增强画面感与细节', '逻辑更顺畅自然'],
};

export function ScriptWriterPanel({
  api, disabled, contentType, script, targetCount,
  onApplyText, onGenerateStoryboard, onNotice,
}: {
  api: ApiFn; disabled?: boolean; contentType: string; script: string; targetCount: number;
  onApplyText: (text: string, type: string) => void;
  onGenerateStoryboard: (text: string, type: string) => Promise<void>;
  onNotice: (msg: string) => void;
}) {
  const [mode, setMode] = useState<'generate' | 'optimize'>('generate');
  const [genType, setGenType] = useState<string>(contentType || 'script');
  const [idea, setIdea] = useState('');
  const [instruction, setInstruction] = useState('');
  const [busy, setBusy] = useState(false);
  const [chainBusy, setChainBusy] = useState(false);
  const [lastResult, setLastResult] = useState<AssistResponse | null>(null);

  const runAssist = async () => {
    setBusy(true);
    try {
      const r = await api<AssistResponse>('/script/assist', {
        method: 'POST',
        body: JSON.stringify({
          mode, content_type: genType,
          idea: idea.trim(),
          existing_text: script,
          instruction: instruction.trim(),
        }),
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

  const oneClickStoryboard = async () => {
    const text = script.trim();
    if (!text) { onNotice('剧本/歌词为空：请先点击上方「生成」，或在下方输入文本'); return; }
    setChainBusy(true);
    try {
      await onGenerateStoryboard(text, genType || contentType);
    } finally { setChainBusy(false); }
  };

  const suggestions = (mode === 'generate' ? STYLE_IDEAS[genType] : OPTIMIZE_PRESETS[genType]) || [];

  return (
    <section className="panel scriptPanel" style={{ marginBottom: 16 }} aria-label="AI 编剧与作词">
      <div className="row space">
        <h2 style={{ margin: 0 }}>🪄 AI 编剧 / 作词工作台</h2>
        <span className="tag">想法 → 剧本/歌词 → 分镜草稿 一条龙</span>
      </div>
      <p className="hint">说出你的想法和构思，让大模型帮你写故事或歌词，或对现有文本做润色改写；生成后可直接一键生成分镜草稿。大模型接口在上方「分镜大模型（LLM）引擎」里配置。</p>

      <div className="row" style={{ gap: 8, marginBottom: 10 }}>
        <button type="button" className={mode === 'generate' ? 'primary' : ''} onClick={() => setMode('generate')}>📝 按想法生成新作品</button>
        <button type="button" className={mode === 'optimize' ? 'primary' : ''} onClick={() => setMode('optimize')}>✨ 优化 / 润色现有文本</button>
        <label className="field" style={{ margin: 0, flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          <span>作品类型</span>
          <select aria-label="编剧作品类型" value={genType} onChange={e => setGenType(e.target.value)} style={{ width: 'auto', minWidth: 170 }}>
            <option value="script">故事 / 剧情剧本</option>
            <option value="lyrics">歌词（用于 MV）</option>
            <option value="advertisement">广告短片脚本</option>
            <option value="custom">其他创意文本</option>
          </select>
        </label>
      </div>

      {mode === 'generate' ? (
        <label className="field">你的想法与构思（越具体越好：题材、主角、场景、情绪走向、想要的风格）
          <textarea aria-label="创作构思" rows={3} value={idea} onChange={e => setIdea(e.target.value)}
            placeholder={genType === 'lyrics'
              ? '例如：写一首关于草原和母亲的慢歌，从清晨第一缕阳光写到夕阳，表达辽阔、思念与温柔……'
              : '例如：深夜咖啡馆里，女侦探拿到了线人冒死带来的铁盒，刚走出店门就被人跟踪……'} />
        </label>
      ) : (
        <>
          <label className="field">修改 / 优化要求（下方剧本框里的现有文本就是要优化的内容）
            <textarea aria-label="优化要求" rows={3} value={instruction} onChange={e => setInstruction(e.target.value)}
              placeholder="例如：保留主线剧情，但把对话写得更简短有张力，多加一些眼神和手部动作细节，方便 AI 生成分镜……" />
          </label>
          <p className="hint">💡 当前文本框已有 {script.length} 字{script.trim() ? '' : '（目前为空，可切换到「按想法生成」）'}；优化前原文会自动作为历史修订保存在后端，不会被覆盖丢失。</p>
        </>
      )}

      {suggestions.length > 0 && <div className="row" style={{ gap: 6, marginBottom: 10 }}>
        <span className="hint">快捷灵感：</span>
        {suggestions.map(s => (
          <button key={s} type="button" style={{ padding: '4px 10px', fontSize: 12 }}
            onClick={() => mode === 'generate' ? setIdea(old => old ? old + '；' + s : s) : setInstruction(s)}>{s}</button>
        ))}
      </div>}

      <div className="row" style={{ gap: 10, flexWrap: 'wrap' }}>
        <button type="button" className="primary" disabled={busy || chainBusy} onClick={() => void runAssist()}>
          {busy ? '大模型正在创作中…' : mode === 'generate' ? '🪄 生成故事 / 歌词' : '✨ 优化现有文本'}
        </button>
        <button type="button" disabled={busy || chainBusy || !script.trim()} title="使用下方剧本框当前内容生成 AI 分镜草稿（保留现有分镜，确认后再导入）"
          onClick={() => void oneClickStoryboard()}>
          {chainBusy ? '正在生成分镜草稿…' : `⚡ 一键生成分镜草稿（目标 ${targetCount} 镜）`}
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
