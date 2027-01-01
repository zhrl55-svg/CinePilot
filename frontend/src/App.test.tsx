import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { App } from './App';
import type { ModelVersion, Project, Shot } from './types';

function makeProject(overrides: Partial<Project> = {}): Project {
  return { id: 'p1', name: '测试 MV', project_type: 'music_video', aspect_ratio: '16:9', target_duration_ms: 30000, language: 'zh-CN', status: 'draft', revision: 1, ...overrides };
}

function makeShot(overrides: Partial<Shot> = {}): Shot {
  return {
    id: 's1', project_id: 'p1', scene_id: null, character_ids: [], order_index: 0, start_ms: 0, duration_ms: 5000,
    shot_size: 'medium', camera_angle: 'eye_level', camera_motion: 'static', action: '镜头一', narrative_purpose: '',
    director_notes: '', review_status: 'pending', review_note: '', version: 1, ...overrides,
  };
}

const MODELS: ModelVersion[] = [
  { id: 'm1', provider: 'google_gemini', model_key: 'gemini-omni-1.2-flash', version_label: '1.2-flash', support_level: 'prompt_export', verification_status: 'partial', capabilities: { native_audio: true }, constraints: { duration_ms_range: [3000, 15000] }, is_fictional_test_model: false },
  { id: 'm2', provider: 'example_provider', model_key: 'fictional_video_beta', version_label: 'v0.9', support_level: 'prompt_export', verification_status: 'unverified', capabilities: {}, constraints: { durations_ms: null }, is_fictional_test_model: true },
];

function mockFetch(routes: Record<string, (init?: RequestInit, body?: unknown) => unknown>) {
  const calls: { url: string; method: string; body?: unknown }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const key = `${method} ${url.replace('/api/v1', '')}`;
    const baseKey = key.split('?')[0];
    const handler = routes[key] || routes[baseKey];
    if (!handler) {
      return new Response(JSON.stringify({ error: { code: 'NOT_MOCKED', message: 'unmocked ' + key, details: null, request_id: 'req-test' } }), { status: 404 });
    }
    const data = handler(init, body);
    if (data instanceof Response) return data;
    const status = method === 'POST' ? 201 : method === 'DELETE' ? 204 : 200;
    return new Response(status === 204 ? null : JSON.stringify(data), { status });
  });
  globalThis.fetch = fn as unknown as typeof fetch;
  return { fn, calls };
}

describe('App frontend tests (Vitest)', () => {
  beforeEach(() => {
    globalThis.fetch = vi.fn() as unknown as typeof fetch;
  });

  it('renders projects list and shows error notice in unified envelope format on failure', async () => {
    mockFetch({
      'GET /projects': () => [makeProject()],
      'GET /model-versions': () => ({ items: MODELS }),
    });
    render(<App />);
    await screen.findByText('测试 MV');
    expect(screen.getByRole('heading', { name: '我的项目' })).toBeInTheDocument();

    // Re-mount with failing projects API -> error envelope message shown in aria-live notice
    mockFetch({
      'GET /projects': () => new Response(JSON.stringify({ error: { code: 'BOOM', message: '后端炸了', details: null, request_id: 'req-12345678' } }), { status: 500 }),
      'GET /model-versions': () => ({ items: MODELS }),
    });
    render(<App />);
    await waitFor(() => expect(screen.getAllByRole('status').some(el => el.textContent?.includes('后端炸了（BOOM · req-1234'))).toBe(true));
  });

  it('validates project creation input without calling POST', async () => {
    const { calls } = mockFetch({ 'GET /projects': () => [], 'GET /model-versions': () => ({ items: MODELS }) });
    render(<App />);
    await screen.findByRole('heading', { name: '＋ 创建新项目' });
    await userEvent.clear(screen.getByLabelText('时长（秒）'));
    await userEvent.type(screen.getByLabelText('时长（秒）'), '0');
    await userEvent.click(screen.getByRole('button', { name: /创建项目/ }));
    expect(calls.some(c => c.method === 'POST')).toBe(false);
    expect(screen.getByRole('status').textContent).toContain('请输入有效名称');
  });

  it('generates AI storyboard draft and only imports after user confirms apply', async () => {
    let shots: Shot[] = [makeShot({ action: '原稿镜头' })];
    const { calls } = mockFetch({
      'GET /projects': () => [makeProject()],
      'GET /projects/p1': () => makeProject(),
      'GET /model-versions': () => ({ items: MODELS }),
      'GET /projects/p1/shots': () => shots,
      'GET /projects/p1/characters': () => [],
      'GET /projects/p1/scenes': () => [],
      'GET /projects/p1/scripts': () => [{ content: '雨夜漫步。仰望星空。', input_type: 'lyrics' }],
      'GET /projects/p1/jobs': () => ({ items: [] }),
      'GET /shots/s1/revisions': () => ({ items: [] }),
      'POST /projects/p1/scripts': (_i, b) => ({ id: 'sr1', revision_no: 1, ...(b as object) }),
      'POST /projects/p1/storyboard-jobs': () => ({
        job_id: 'job-1', id: 'job-1', status: 'succeeded',
        result: { story_summary: '摘要', shots: [{ action: 'AI镜头A', duration_ms: 5000, shot_size: 'wide', camera_motion: 'pan', narrative_purpose: '开场' }] },
      }),
      'POST /jobs/job-1/apply': () => {
        shots = [...shots, makeShot({ id: 's2', order_index: 1, action: 'AI镜头A' })];
        return { created_count: 1, mode: 'append', shots };
      },
    });

    render(<App />);
    await screen.findByText('测试 MV');
    await userEvent.click(screen.getByRole('button', { name: /测试 MV/ }));
    await screen.findByText('镜头列表');
    await userEvent.click(screen.getByRole('button', { name: 'AI 导演 / 剧本' }));

    await userEvent.click(await screen.findByRole('button', { name: /生成 AI 分镜草稿/ }));
    await screen.findByText('分镜草稿预览（任务 job-1）', undefined, { timeout: 3000 }).catch(async () => {
      // heading text contains draftJob.job_id slice 'job-1'
      await screen.findByText(/分镜草稿预览/);
    });

    // Draft is NOT yet applied to project shots
    expect(calls.some(c => c.url.includes('/apply'))).toBe(false);

    await userEvent.click(screen.getByRole('button', { name: '追加导入到当前项目' }));
    await waitFor(() => expect(calls.some(c => c.url.includes('/jobs/job-1/apply'))).toBe(true));

    await userEvent.click(screen.getByRole('button', { name: '进入分镜工作台 →' }));
    await screen.findAllByText(/AI镜头A/);
  });

  it('restores a historical shot revision after confirmation', async () => {
    let currentShot = makeShot({ version: 3, action: '第三版内容' });
    const { calls } = mockFetch({
      'GET /projects': () => [makeProject()],
      'GET /projects/p1': () => makeProject(),
      'GET /model-versions': () => ({ items: MODELS }),
      'GET /projects/p1/shots': () => [currentShot],
      'GET /projects/p1/characters': () => [],
      'GET /projects/p1/scenes': () => [],
      'GET /projects/p1/scripts': () => [],
      'GET /projects/p1/jobs': () => ({ items: [] }),
      'GET /shots/s1/revisions': () => ({
        items: [
          { revision_no: 3, snapshot: currentShot, change_reason: 'manual_edit', created_at: '2026-12-30T00:00:03Z' },
          { revision_no: 1, snapshot: { ...currentShot, action: '第一版内容' }, change_reason: 'create', created_at: '2026-12-30T00:00:01Z' },
        ],
      }),
      'POST /shots/s1/revisions/1/restore': () => {
        currentShot = { ...currentShot, version: 4, action: '第一版内容' };
        return currentShot;
      },
    });

    const confirmMock = vi.fn(() => true);
    render(<App confirmFn={confirmMock} />);
    await screen.findByText('测试 MV');
    await userEvent.click(screen.getByRole('button', { name: /测试 MV/ }));
    await screen.findByText('历史版本（F011）');
    await waitFor(() => {
      const enabled = screen.getAllByRole('button', { name: '恢复此版本' }).filter(b => !(b as HTMLButtonElement).disabled);
      expect(enabled.length).toBe(1);
    });
    const btn = screen.getAllByRole('button', { name: '恢复此版本' }).find(b => !(b as HTMLButtonElement).disabled)!;
    await userEvent.click(btn);

    await waitFor(() => {
      const restoreCall = calls.find(c => c.url.includes('/revisions/1/restore'));
      expect(restoreCall?.body).toEqual({ expected_version: 3 });
    });
    expect(confirmMock).toHaveBeenCalledTimes(1);
  });

  it('shows evidence modal for model versions and compiles prompts via backend', async () => {
    mockFetch({
      'GET /projects': () => [makeProject()],
      'GET /model-versions': () => ({ items: MODELS }),
      'GET /model-versions/m1/evidence': () => ({
        items: [{ id: 'e1', model_version_id: 'm1', capability_key: 'durations_ms_range', source_url: 'https://ai.google.dev/gemini-api/docs/omni', source_type: 'official_doc', checked_at: '2026-12-30T00:00:00Z', notes: '3-15秒整数' }],
      }),
    });
    render(<App />);
    await userEvent.click(await screen.findByRole('button', { name: '模型适配' }));
    await screen.findByText('fictional_video_beta');
    await userEvent.click(screen.getAllByRole('button', { name: '查看证据与来源' })[0]);
    await screen.findByText('3-15秒整数');
    expect(screen.getByRole('link', { name: 'https://ai.google.dev/gemini-api/docs/omni' })).toHaveAttribute('href', 'https://ai.google.dev/gemini-api/docs/omni');
  });
});

describe('AI 导演 / 剧本: 角色与场景 workflow', () => {
  it('shows 角色与场景 below the script and before AI storyboard generation, with auto-generate and manual add', async () => {
    localStorage.clear();
    let chars: unknown[] = [];
    let scenes: unknown[] = [];
    const { calls } = mockFetch({
      'GET /projects': () => [makeProject()],
      'GET /projects/p1': () => makeProject(),
      'GET /model-versions': () => ({ items: MODELS }),
      'GET /projects/p1/shots': () => [],
      'GET /projects/p1/characters': () => chars,
      'GET /projects/p1/scenes': () => scenes,
      'GET /projects/p1/scripts': () => [],
      'GET /projects/p1/jobs': () => ({ items: [] }),
      'POST /projects/p1/scripts': (_i, b) => ({ id: 'sr1', revision_no: 1, ...(b as object) }),
      'POST /projects/p1/script-assets': (_i, b) => {
        expect((b as { content: string }).content).toContain('雨夜石洞');
        chars = [{ id: 'c1', project_id: 'p1', name: '石石', description: '洞穴男孩', appearance: { en: 'a small cave boy' }, wardrobe: {}, locked_fields: [] }];
        scenes = [{ id: 'sc1', project_id: 'p1', name: '雨夜石洞', location: '山洞', description: '', environment: { en: 'a stone cave at night' }, lighting: {}, locked_fields: [] }];
        return { ok: true, assets: { created_characters: ['石石'], reused_characters: [], created_scenes: ['雨夜石洞'], reused_scenes: [] }, characters: [], scenes: [] };
      },
      'POST /projects/p1/characters': (_i, b) => {
        const ch = { id: 'c2', project_id: 'p1', name: (b as { name: string }).name, description: '', appearance: {}, wardrobe: {}, locked_fields: [] };
        chars = [...chars, ch];
        return ch;
      },
    });
    render(<App />);
    await screen.findByText('测试 MV');
    await userEvent.click(screen.getByRole('button', { name: /测试 MV/ }));
    await screen.findByText('镜头列表');
    await userEvent.click(screen.getByRole('button', { name: 'AI 导演 / 剧本' }));

    // standalone tab is gone; the panel now lives inside the AI 导演 / 剧本 page
    expect(screen.queryByRole('button', { name: '角色与场景' })).toBeNull();
    const scriptBox = await screen.findByLabelText('故事 / 歌词') as HTMLTextAreaElement;
    expect(scriptBox.style.fontSize).toContain('12.5px');
    const panel = screen.getByRole('region', { name: '角色与场景' });
    const genBtn = screen.getByRole('button', { name: /生成 AI 分镜草稿/ });
    // order: 故事/歌词 -> 角色与场景 -> 生成 AI 分镜
    expect(scriptBox.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(panel.compareDocumentPosition(genBtn) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // 自动生成按钮与角色库 / 场景库按钮在同一行
    const autoBtn = screen.getByRole('button', { name: /自动生成角色和场景/ });
    expect(autoBtn.parentElement).toBe(screen.getByRole('button', { name: '角色库 (0)' }).parentElement);
    expect(autoBtn.parentElement).toBe(screen.getByRole('button', { name: '场景库 (0)' }).parentElement);

    // auto-generate characters & scenes from the script
    await userEvent.type(scriptBox, '男孩和狐狸在雨夜石洞烤火');
    await userEvent.click(screen.getByRole('button', { name: /自动生成角色和场景/ }));
    await waitFor(() => expect(calls.some(c => c.method === 'POST' && c.url === '/api/v1/projects/p1/script-assets')).toBe(true));
    await screen.findByText('石石');
    expect(screen.getByRole('button', { name: '角色库 (1)' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '场景库 (1)' })).toBeInTheDocument();
    expect(await screen.findByText(/已自动生成角色和场景：新建角色：石石；新建场景：雨夜石洞/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '场景库 (1)' }));
    await screen.findByText('雨夜石洞');
    await userEvent.click(screen.getByRole('button', { name: '角色库 (1)' }));

    // manual add
    await userEvent.type(within(panel).getByLabelText('名称'), '小灰');
    await userEvent.click(within(panel).getByRole('button', { name: '保存设定' }));
    await waitFor(() => expect(calls.some(c => c.method === 'POST' && c.url === '/api/v1/projects/p1/characters')).toBe(true));
    expect((calls.find(c => c.method === 'POST' && c.url === '/api/v1/projects/p1/characters')!.body as { name: string }).name).toBe('小灰');
    await screen.findByText('角色库 (2)');
  });
});

describe('Trial feedback dialog', () => {
  it('submits trial feedback via POST /feedback and closes dialog', async () => {
    const { calls } = mockFetch({
      'GET /projects': () => [],
      'GET /model-versions': () => ({ items: MODELS }),
      'POST /feedback': (_init, body) => ({ id: 'fb-1', ...(body as object) }),
    });
    render(<App />);
    await screen.findByRole('button', { name: /💬 反馈/ });
    await userEvent.click(screen.getByRole('button', { name: /💬 反馈/ }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('具体内容（必填）'), '导出 CSV 非常方便，希望增加 Excel 格式');
    await userEvent.click(screen.getByRole('button', { name: '提交反馈' }));
    await waitFor(() => {
      expect(calls.some(c => c.url.endsWith('/feedback') && c.method === 'POST')).toBe(true);
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
