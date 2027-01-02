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
    expect(screen.queryByLabelText('正向提示词')).toBeNull();
    expect(screen.queryByRole('heading', { name: /槽位映射/ })).toBeNull();
    await userEvent.click(await screen.findByRole('button', { name: '手动调整槽位映射' }));
    expect((await screen.findByLabelText('正向提示词') as HTMLSelectElement).value).toBe('3::prompt');
    await userEvent.click(screen.getByRole('button', { name: '▣ 保存映射设置' }));
    await waitFor(() => expect(mappingSaved).toBe(true));
  });

  it('supports background headless start, ownership badge and managed-only stop without preflight button', async () => {
    let serverOnline = false;
    const managed = { pid: 4321, base_url: 'http://127.0.0.1:8188' };
    mockFetch({
      'GET /comfyui/status': () => serverOnline
        ? { online: true, base_url: 'http://127.0.0.1:8188', source: 'cinepilot_managed', managed_pid: 4321, message: '在线', gpus: [{ name: 'RTX', vram_free_mb: 9000, vram_total_mb: 12288 }], queue: { running: 0, pending: 0 } }
        : { online: false, base_url: 'http://127.0.0.1:8188', source: 'offline', message: '未连接到 8188' },
      'GET /comfyui/server/installations': { installations: [{ install_dir: 'D:/Comfy-Desktop/ComfyUI-Installs/comfyui (2)/ComfyUI', custom_nodes_count: 18, python_found: true }], managed: { managed_running: false } },
      'GET /comfyui/server/logs': { managed_running: true, lines: ['To see the GUI go to: http://127.0.0.1:8188'] },
      'POST /comfyui/server/start': () => {
        serverOnline = true;
        return { started: true, online: true, managed: true, message: '后台启动成功' };
      },
      'POST /comfyui/server/stop': (b: unknown) => {
        if (!(b as { comfyui_base_url?: string }).comfyui_base_url) throw new Error('should target url');
        serverOnline = false;
        return { stopped_pids: [4321], message: '已停止后台进程' };
      },
      'GET /comfyui/templates': {
        items: [{
          id: 't1', name: 'H3 预检流', model_family: 'minimax_h3', source_format: 'canvas', node_count: 1,
          slot_mapping: { prompt: { node_id: '3', field: 'prompt' }, input_image: null }, cloud_risk_nodes: [], is_preset: false,
          workflow_json: { '3': { class_type: 'MiniMaxH3ImageToVideo', inputs: { prompt: 'hi' } } },
        }],
      },
      'GET /comfyui/jobs': { items: [] },
      'POST /comfyui/preflight': {
        ok: false, summary: '预检未通过：1 处模型/媒体文件在本机找不到。', checked_node_count: 12,
        missing_node_types: [],
        invalid_combo_values: [{ node_id: '1', class_type: 'UNETLoader', field: 'unet_name', value: 'missing.safetensors', is_model_file: true, sample_choices: ['a.safetensors'], choices_count: 1 }],
        cloud_risk_nodes: [],
      },
    });

    render(<ComfyPanel api={createApi()} project={null} shots={[]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByRole('button', { name: /后台启动 ComfyUI（无窗口）/ });
    expect(screen.queryByRole('button', { name: /停止后台 ComfyUI/ })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /后台启动 ComfyUI（无窗口）/ }));
    await screen.findByText(/CinePilot 后台进程/);
    expect(screen.getByRole('button', { name: /停止后台 ComfyUI/ })).toBeInTheDocument();

    await userEvent.click(await screen.findByText('H3 预检流'));
    expect(screen.queryByRole('button', { name: /运行前预检/ })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /停止后台 ComfyUI/ }));
    await screen.findByRole('button', { name: /后台启动 ComfyUI（无窗口）/ });
    expect(serverOnline).toBe(false);
    expect(managed.pid).toBe(4321);
  });
});

describe('ComfyPanel resolution dropdown', () => {
  it('offers combined landscape/portrait resolution options and persists choice', async () => {
    localStorage.clear();
    mockFetch({
      'GET /comfyui/status': { online: true, base_url: 'http://127.0.0.1:8188', message: '在线' },
      'GET /comfyui/templates': { items: [] },
      'GET /comfyui/jobs': { items: [] },
    });
    render(<ComfyPanel api={createApi()} project={{ id: 'p1', name: '测试', aspect_ratio: '16:9' } as never} shots={[{ id: 's1', action: '奔跑', duration_ms: 3000 } as never]} confirmFn={() => true} onNotice={() => {}} />);
    const sel = await screen.findByLabelText('画面尺寸档位') as HTMLSelectElement;
    const values = Array.from(sel.options).map(o => o.value);
    expect(values).toContain('1280x704');
    expect(values).toContain('704x1280');
    expect(screen.queryByText(/覆盖宽度/)).toBeNull();
    fireEvent.change(sel, { target: { value: '704x1280' } });
    expect(localStorage.getItem('cinepilot_comfy_size')).toBe('704x1280');
  });
});

it('submits selected shots in order from the main submit button', async () => {
  localStorage.clear();
  const template = {
    id: 't1', name: '本地模板', model_family: 'custom', source_format: 'api', node_count: 1,
    slot_mapping: {}, cloud_risk_nodes: [], is_preset: false,
    workflow_json: { '1': { class_type: 'SaveVideo', inputs: {} } },
  };
  const calls = mockFetch({
    'GET /comfyui/status': { online: true, base_url: 'http://127.0.0.1:8188', message: '在线' },
    'GET /comfyui/templates': { items: [template] },
    'GET /comfyui/jobs': { items: [] },
    'POST /comfyui/jobs': (body: { shot_id: string }) => ({ id: 'job-' + body.shot_id }),
    'GET /comfyui/jobs/job-s1': { status: 'succeeded' },
    'GET /comfyui/jobs/job-s2': { status: 'succeeded' },
  });
  render(<ComfyPanel api={createApi()} project={{ id: 'p1', name: '项目', aspect_ratio: '16:9' } as never}
    shots={[{ id: 's1', action: '奔跑', duration_ms: 3000 }, { id: 's2', action: '停下', duration_ms: 3000 }] as never}
    confirmFn={() => true} onNotice={() => {}} />);
  await screen.findByText('本地模板');
  await userEvent.click(screen.getByRole('button', { name: /选用此模板/ }));
  await userEvent.click(screen.getByText(/多镜头生成队列/));
  await userEvent.click(screen.getByRole('checkbox', { name: /S002/ }));
  await userEvent.click(screen.getByRole('checkbox', { name: /S001/ }));
  expect(calls.filter(c => c.method === 'POST' && c.url === '/comfyui/jobs')).toHaveLength(0);
  expect(screen.queryByRole('button', { name: '按当前顺序启动队列' })).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: /提交到 ComfyUI 生成/ }));
  await waitFor(() => expect(calls.filter(c => c.method === 'POST' && c.url === '/comfyui/jobs')).toHaveLength(2));
  expect(calls.filter(c => c.method === 'POST' && c.url === '/comfyui/jobs').map(c => (c.body as { shot_id: string }).shot_id))
    .toEqual(['s2', 's1']);
});

describe('ComfyPanel per-project template persistence', () => {
  it('restores chosen template when switching back to a project and hides mapping panel by default', async () => {
    localStorage.clear();
    const mkTpl = (id: string, name: string) => ({
      id, name, model_family: 'ltx25', source_format: 'api', node_count: 20,
      slot_mapping: { prompt: { node_id: '9', field: 'text' } }, cloud_risk_nodes: [], is_preset: true,
      workflow_json: { '9': { class_type: 'CLIPTextEncode', inputs: { text: 'hi' } } },
    });
    mockFetch({
      'GET /comfyui/status': { online: true, base_url: 'http://127.0.0.1:8188', message: '在线' },
      'GET /comfyui/templates': { items: [mkTpl('ta', '模板A'), mkTpl('tb', '模板B')] },
      'GET /comfyui/jobs': { items: [] },
    });
    const proj1 = { id: 'p1', name: '项目一', aspect_ratio: '16:9' } as never;
    const proj2 = { id: 'p2', name: '项目二', aspect_ratio: '16:9' } as never;
    const shots = [{ id: 's1', action: '奔跑', duration_ms: 3000 } as never];
    const { rerender } = render(<ComfyPanel api={createApi()} project={proj1} shots={shots} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByText('模板A');
    // Default: no mapping panel heading visible
    expect(screen.queryByRole('heading', { name: /槽位映射/ })).toBeNull();

    // Select 模板A in project 1
    const cardA = screen.getByText('模板A').closest('.assetCard')!;
    await userEvent.click(Array.from(cardA.querySelectorAll('button')).find(b => b.textContent?.includes('选用此模板'))!);
    await waitFor(() => expect(localStorage.getItem('cinepilot_comfy_tpl:p1')).toBe('ta'));

    // Switch to project 2 and select 模板B
    rerender(<ComfyPanel api={createApi()} project={proj2} shots={shots} confirmFn={() => true} onNotice={() => {}} />);
    const cardB = screen.getByText('模板B').closest('.assetCard')!;
    await userEvent.click(Array.from(cardB.querySelectorAll('button')).find(b => b.textContent?.includes('选用此模板'))!);
    await waitFor(() => expect(localStorage.getItem('cinepilot_comfy_tpl:p2')).toBe('tb'));

    // Switch back to project 1 -> active template should become 模板A again
    rerender(<ComfyPanel api={createApi()} project={proj1} shots={shots} confirmFn={() => true} onNotice={() => {}} />);
    await waitFor(() => expect(screen.getByText('✓ 当前工作流：模板A')).toBeInTheDocument());
  });
});
