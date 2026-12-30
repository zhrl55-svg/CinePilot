import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ComfyPanel } from './ComfyPanel';
import { createApi } from './api';

function mockFetch(routes: Record<string, unknown>) {
  const calls: { url: string; method: string; body?: unknown }[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace('/api/v1', '');
    const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const key = `${method} ${url.split('?')[0]}`;
    if (!(key in routes)) {
      return new Response(JSON.stringify({ error: { code: '404', message: 'nf', details: null, request_id: 'r' } }), { status: 404 });
    }
    const data = typeof routes[key] === 'function' ? (routes[key] as (b: unknown) => unknown)(body) : routes[key];
    return new Response(JSON.stringify(data), { status: 200 });
  }) as unknown as typeof fetch;
  return calls;
}

describe('ComfyPanel', () => {
  beforeEach(() => { globalThis.fetch = vi.fn() as unknown as typeof fetch; });

  it('shows friendly offline notice and allows saving slot mapping', async () => {
    let mappingSaved = false;
    mockFetch({
      'GET /comfyui/status': { online: false, base_url: 'http://127.0.0.1:8188', message: '未连接到 http://127.0.0.1:8188。请先启动 ComfyUI Desktop' },
      'GET /comfyui/templates': { items: [] },
      'GET /comfyui/jobs': { items: [] },
      'POST /comfyui/templates/import': {
        template: {
          id: 't1', name: '测试 H3 流', model_family: 'minimax_h3', source_format: 'canvas', node_count: 1,
          slot_mapping: { prompt: { node_id: '3', field: 'prompt' }, width: null, height: null, length: null },
          cloud_risk_nodes: [], is_preset: false,
          workflow_json: { '3': { class_type: 'MiniMaxH3ImageToVideo', inputs: { prompt: 'hi', width: 1344 } } },
        },
      },
      'PATCH /comfyui/templates/t1': (b: unknown) => {
        mappingSaved = true;
        return {
          id: 't1', name: '测试 H3 流', model_family: 'minimax_h3', source_format: 'canvas', node_count: 1,
          slot_mapping: (b as { slot_mapping: unknown }).slot_mapping, cloud_risk_nodes: [], is_preset: false,
          workflow_json: { '3': { class_type: 'MiniMaxH3ImageToVideo', inputs: { prompt: 'hi', width: 1344 } } },
        };
      },
    });
    render(<ComfyPanel api={createApi()} project={null} shots={[]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByText(/请先启动 ComfyUI Desktop/);
    expect(screen.getByText('○ 离线')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /提交到 ComfyUI 生成/ })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '粘贴 JSON 文本' }));
    fireEvent.change(screen.getByLabelText(/粘贴 ComfyUI JSON/), { target: { value: JSON.stringify({ nodes: [], links: [] }) } });
    await userEvent.click(screen.getByRole('button', { name: '解析并导入 JSON' }));
    expect((await screen.findByLabelText('正向提示词') as HTMLSelectElement).value).toBe('3::prompt');
    await userEvent.click(screen.getByRole('button', { name: '▣ 保存映射设置' }));
    await waitFor(() => expect(mappingSaved).toBe(true));
  });
});
