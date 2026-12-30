import React, { useCallback, useEffect, useState } from 'react';
import type { ApiFn } from './api';

type LlmConfigView = {
  provider: string;
  base_url: string;
  model: string;
  timeout_s: number;
  api_key_configured: boolean;
  api_key_hint: string;
};

type Preset = { key: string; label: string; provider: string; base_url: string; model: string; hint: string };

const PRESETS: Preset[] = [
  { key: 'mock', label: '本地免费离线分镜（无需 Key）', provider: 'mock', base_url: '', model: '', hint: '内置规则引擎，支持 MV 意境、对话正反打与动作拆解，零费用不联网。' },
  { key: 'ollama', label: '本地 Ollama（免费）', provider: 'openai_compatible', base_url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b-instruct', hint: '需先在本地运行 `ollama run qwen2.5:7b-instruct`，无需真实 Key。' },
  { key: 'lmstudio', label: '本地 LM Studio（免费）', provider: 'openai_compatible', base_url: 'http://127.0.0.1:1234/v1', model: 'local-model', hint: '在 LM Studio 的 Developer / Local Server 页启动服务后填写已加载模型名。' },
  { key: 'deepseek', label: '云端 DeepSeek', provider: 'openai_compatible', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', hint: '需填入你自己的 DeepSeek API Key，复杂剧本理解效果最好（会产生 API 费用）。' },
  { key: 'doubao', label: '云端火山方舟（豆包）', provider: 'openai_compatible', base_url: 'https://ark.cn-beijing.volces.com/api/v3', model: '', hint: '模型名填火山方舟控制台里的接入点 ID（ep-xxxxxxxx）或模型 ID，需填 API Key。' },
];

export function LlmSettingsPanel({ api, onNotice }: { api: ApiFn; onNotice: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const [cfg, setCfg] = useState<LlmConfigView | null>(null);
  const [preset, setPreset] = useState('mock');
  const [provider, setProvider] = useState('mock');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [clearKey, setClearKey] = useState(false);
  const [timeoutS, setTimeoutS] = useState(60);
  const [busy, setBusy] = useState(false);
  const [testResult, setTestResult] = useState('');

  const applyView = useCallback((v: LlmConfigView) => {
    setCfg(v);
    setProvider(v.provider || 'mock');
    setBaseUrl(v.base_url || '');
    setModel(v.model || '');
    setTimeoutS(Number(v.timeout_s || 60));
    const matched = PRESETS.find(p => p.provider === v.provider && (p.key === 'mock' || p.base_url === v.base_url));
    setPreset(matched ? matched.key : 'custom');
    setApiKey('');
    setClearKey(false);
  }, []);

  useEffect(() => {
    api<LlmConfigView>('/settings/llm').then(applyView).catch(() => { /* keep defaults offline */ });
  }, [api, applyView]);

  const onPresetChange = (key: string) => {
    setPreset(key);
    setTestResult('');
    if (key === 'custom') return;
    const p = PRESETS.find(x => x.key === key);
    if (!p) return;
    setProvider(p.provider);
    setBaseUrl(p.base_url);
    setModel(p.model);
    if (p.key === 'mock') { setApiKey(''); setClearKey(false); }
  };

  const save = async (overrideProvider?: string) => {
    setBusy(true);
    setTestResult('');
    try {
      const body: Record<string, unknown> = {
        provider: overrideProvider || provider,
        base_url: baseUrl.trim(),
        model: model.trim(),
        api_key: apiKey.trim(),
        clear_api_key: clearKey,
        timeout_s: timeoutS,
      };
      const v = await api<LlmConfigView & { message?: string }>('/settings/llm', { method: 'PUT', body: JSON.stringify(body) });
      applyView(v);
      onNotice(v.message || 'LLM 分镜设置已保存');
    } catch (e) {
      onNotice('保存 LLM 设置失败：' + (e instanceof Error ? e.message : String(e)));
    } finally {
      setBusy(false);
    }
  };

  const testConnection = async () => {
    setBusy(true);
    setTestResult('正在测试连接…');
    try {
      const r = await api<{ ok: boolean; latency_s?: number; preview?: string; message?: string }>('/settings/llm/test', {
        method: 'POST',
        body: JSON.stringify({
          provider, base_url: baseUrl.trim(), model: model.trim(),
          api_key: apiKey.trim(),
        }),
      });
      setTestResult(r.ok ? `连接成功（${r.latency_s ?? '?'} 秒）${r.preview ? '：' + r.preview : ''}` : `连接失败：${r.message || '未知错误'}`);
    } catch (e) {
      setTestResult('连接失败：' + (e instanceof Error ? e.message : String(e)));
    } finally {
      setBusy(false);
    }
  };

  const activeHint = PRESETS.find(p => p.key === preset)?.hint;

  return (
    <div className="panel" style={{ marginBottom: 16 }}>
      <div className="row space">
        <h3 style={{ margin: 0 }}>🧠 分镜大模型（LLM）引擎</h3>
        <div className="row">
          <span className="tag">{cfg?.provider === 'openai_compatible' ? `外部模型：${cfg.model || cfg.base_url}` : '本地免费离线引擎'}</span>
          <button type="button" className="secondary" onClick={() => setOpen(o => !o)}>{open ? '收起设置' : '配置本地 / 云端 API'}</button>
        </div>
      </div>
      <p className="hint" style={{ marginBottom: open ? 12 : 0 }}>
        当前模式：{cfg?.provider === 'openai_compatible'
          ? `OpenAI 兼容接口（${cfg.base_url || '未填地址'}，模型 ${cfg.model || '未填'}，Key ${cfg.api_key_configured ? '已配置' : '未配置'}）——复杂剧本理解能力取决于所选模型。`
          : '本地内置分镜引擎（无需 Key、不联网、零费用）——已支持识别场次/地点标题、角色台词（自动生成定场全景 + 正反打 + 反应特写）与常见动作拆解，台词与英文视觉提示自动分离。接入 Ollama / LM Studio 或云端大模型可进一步提升复杂多线剧情的理解力。'}
      </p>
      {open && <>
        <div className="row" style={{ flexWrap: 'wrap', gap: 10 }}>
          <label className="field">快捷预设
            <select value={preset} onChange={e => onPresetChange(e.target.value)} aria-label="LLM 快捷预设">
              {PRESETS.map(p => <option key={p.key} value={p.key}>{p.label}</option>)}
              <option value="custom">自定义 OpenAI 兼容接口</option>
            </select>
          </label>
          <label className="field">接口模式
            <select value={provider} onChange={e => setProvider(e.target.value)} aria-label="LLM 接口模式">
              <option value="mock">本地离线规则引擎（mock）</option>
              <option value="openai_compatible">OpenAI 兼容 /chat/completions</option>
            </select>
          </label>
          <label className="field">超时（秒）
            <input type="number" min={5} max={300} value={timeoutS} onChange={e => setTimeoutS(Math.max(5, Math.min(300, Number(e.target.value))))} />
          </label>
        </div>
        {provider === 'openai_compatible' && <div className="row" style={{ flexWrap: 'wrap', gap: 10 }}>
          <label className="field" style={{ minWidth: 280 }}>Base URL
            <input value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:11434/v1" />
          </label>
          <label className="field" style={{ minWidth: 200 }}>模型名称
            <input value={model} onChange={e => setModel(e.target.value)} placeholder="qwen2.5:7b-instruct / deepseek-chat" />
          </label>
          <label className="field" style={{ minWidth: 240 }}>API Key
            <input type="password" value={apiKey} onChange={e => { setApiKey(e.target.value); setClearKey(false); }}
              placeholder={cfg?.api_key_configured ? `已配置（${cfg.api_key_hint}），留空保持不变` : '本地 Ollama 可留空，云端模型必填'} />
          </label>
          {cfg?.api_key_configured && <label className="field" style={{ flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 20 }}>
            <input type="checkbox" checked={clearKey} onChange={e => setClearKey(e.target.checked)} />清除已存 Key
          </label>}
        </div>}
        {activeHint && <p className="hint">{activeHint}</p>}
        <p className="hint">提示：「测试连接」按钮只有在你主动点击时才会向你配置的接口发送一条最小测试请求；保存本身不联网。API Key 仅保存在本机后端本地配置文件（不会入库或出现在界面明文回显）。</p>
        {testResult && <p className="hint" role="status">{testResult}</p>}
        <div className="row">
          <button type="button" onClick={() => void save()} disabled={busy}>{busy ? '处理中…' : '保存设置'}</button>
          {provider === 'openai_compatible' && <button type="button" className="secondary" onClick={() => void testConnection()} disabled={busy}>测试连接</button>}
          {provider !== 'mock' && <button type="button" className="secondary" onClick={() => void save('mock')} disabled={busy}>恢复本地免费离线模式</button>}
        </div>
      </>}
    </div>
  );
}
