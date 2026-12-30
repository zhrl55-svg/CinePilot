import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { LlmSettingsPanel } from './LlmSettingsPanel';
import { createApi } from './api';

function mockFetch(initial: Record<string, unknown>) {
  let cfg = { ...initial } as Record<string, unknown>;
  const calls: { url: string; method: string; body?: Record<string, unknown> }[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace('/api/v1', '');
    const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    if (method === 'GET' && url === '/settings/llm') {
      return new Response(JSON.stringify(cfg), { status: 200 });
    }
    if (method === 'PUT' && url === '/settings/llm') {
      const b = body as Record<string, string>;
      cfg = {
        provider: b.provider,
        base_url: b.base_url || '',
        model: b.model || '',
        timeout_s: b.timeout_s || 60,
        api_key_configured: b.provider === 'openai_compatible',
        api_key_hint: 'sk-…1234',
      };
      return new Response(JSON.stringify({ ...cfg, message: '已保存大模型设置' }), { status: 200 });
    }
    if (method === 'POST' && url === '/settings/llm/test') {
      return new Response(JSON.stringify({ ok: true, latency_s: 0.42, preview: '{"ok": true}' }), { status: 200 });
    }
    return new Response('{}', { status: 404 });
  }) as unknown as typeof fetch;
  return calls;
}

describe('LlmSettingsPanel', () => {
  beforeEach(() => { globalThis.fetch = vi.fn() as unknown as typeof fetch; });

  it('loads current settings, applies Ollama preset and saves without exposing plaintext key', async () => {
    const calls = mockFetch({ provider: 'mock', base_url: '', model: '', timeout_s: 60, api_key_configured: false, api_key_hint: '' });
    const notices: string[] = [];
    render(<LlmSettingsPanel api={createApi()} onNotice={m => notices.push(m)} />);
    await waitFor(() => expect(calls.some(c => c.url === '/settings/llm')).toBe(true));

    await userEvent.click(screen.getByRole('button', { name: '配置本地 / 云端 API' }));
    await userEvent.selectOptions(screen.getByLabelText('LLM 快捷预设'), 'ollama');
    expect(screen.getByDisplayValue('http://127.0.0.1:11434/v1')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '保存设置' }));
    await waitFor(() => expect(calls.some(c => c.method === 'PUT')).toBe(true));
    const put = calls.find(c => c.method === 'PUT')!;
    expect(put.body?.provider).toBe('openai_compatible');
    expect(notices.some(n => n.includes('已保存'))).toBe(true);
    expect(screen.queryByDisplayValue('ollama')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: '测试连接' }));
    await screen.findByText(/连接成功（0.42 秒）/);
  });

  it('restores local offline mode with one click', async () => {
    const calls = mockFetch({ provider: 'openai_compatible', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', timeout_s: 60, api_key_configured: true, api_key_hint: 'sk-…1234' });
    render(<LlmSettingsPanel api={createApi()} onNotice={() => {}} />);
    await screen.findByText(/外部模型：deepseek-chat/);
    await userEvent.click(screen.getByRole('button', { name: '配置本地 / 云端 API' }));
    await userEvent.click(screen.getByRole('button', { name: '恢复本地免费离线模式' }));
    await waitFor(() => {
      const puts = calls.filter(c => c.method === 'PUT');
      expect(puts.length).toBeGreaterThan(0);
      expect(puts[puts.length - 1].body?.provider).toBe('mock');
    });
  });
});
