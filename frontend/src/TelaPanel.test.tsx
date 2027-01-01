import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { TelaPanel } from './TelaPanel';
import { createApi } from './api';
import type { Project, Shot } from './types';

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

const PROJECT: Project = { id: 'p1', name: '测试项目', project_type: 'music_video', aspect_ratio: '16:9', target_duration_ms: 30000, language: 'zh-CN', status: 'draft', revision: 1 };
const SHOT: Shot = {
  id: 's1', project_id: 'p1', scene_id: null, character_ids: [], order_index: 0, start_ms: 0, duration_ms: 3000,
  shot_size: 'medium', camera_angle: 'eye_level', camera_motion: 'slow push in',
  action: '女主站在雨后的霓虹街头抬头望天', narrative_purpose: '', director_notes: '', review_status: 'pending', review_note: '', version: 1,
};

describe('TelaPanel', () => {
  beforeEach(() => { globalThis.fetch = vi.fn() as unknown as typeof fetch; });

  it('shows offline notice, starts the hidden service on demand and renders health badges', async () => {
    let online = false;
    mockFetch({
      'GET /tela/status': () => online
        ? { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'cinepilot_managed', managed_pid: 777, version: '0.5.26', gpu: 'RTX 3060', vram_loaded: false, vram_free_mb: 11253, jobs_in_progress: 0, jobs_queued: 0, renders: 0, models: ['minimax-h3-fl2va-int4.safetensors'], message: 'ok', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } }
        : { online: false, ready: false, base_url: 'http://127.0.0.1:8765', source: 'offline', models: [], message: '未连接到 tela 服务', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'POST /tela/server/start': () => { online = true; return { started: true, online: true, managed: true, message: '已后台启动 tela serve' }; },
      'POST /tela/server/stop': () => { online = false; return { stopped_pids: [777], message: '已停止' }; },
      'GET /tela/jobs': { items: [] },
    });
    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByText(/未连接到 tela 服务/);
    expect(screen.queryByText(/本地 tela · MiniMax-H3/)).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: /后台启动 tela serve（无窗口）/ }));
    expect(await screen.findByRole('button', { name: /停止后台 tela serve/ })).toBeInTheDocument();
  });

  it('auto-compiles prompt into editor and submits directly without preflight button', async () => {
    let jobs: unknown[] = [];
    const calls = mockFetch({
      'GET /tela/status': { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'external', version: '0.5.26', gpu: 'RTX 3060', vram_loaded: true, vram_free_mb: 3000, jobs_in_progress: 0, jobs_queued: 0, renders: 1, models: ['minimax-h3-fl2va-int4.safetensors'], message: '在线', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'GET /shots/s1/reference-images': { items: [] },
      'GET /gpu/status': { tela: { online: true }, comfyui: { online: false } },
      'GET /shots/s1/compiled-prompt': { prompt: 'subject_definitions:\n<Subject 1>: English compiled prompt', plain_english: 'English compiled prompt', cn: '女主站在雨后的霓虹街头', has_visual_en: true },
      'POST /prompts/translate': { english: 'Translated English prompt', chinese: '中文镜像译文', used_llm: true, note: '' },
      'POST /tela/jobs': () => {
        jobs = [{ id: 'job-12345678', project_id: 'p1', shot_id: 's1', mode: 't2va', remote_video_id: 'vid_abc', status: 'succeeded', progress: 100, compiled_prompt_text: 'subject_definitions: test', error_message: null, created_at: '2026-12-30T10:00:00Z', result_files: [{ filename: 'tela_job-123_t2va.mp4', local_path: 'D:/out/tela_job-123_t2va.mp4', media_type: 'video/mp4', kind: 'video', download_url: '/api/v1/tela/jobs/job-12345678/files/tela_job-123_t2va.mp4' }] }];
        return jobs[0];
      },
      'GET /tela/jobs': () => ({ items: jobs }),
    });

    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByLabelText('画面尺寸档位');
    await waitFor(() => expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toContain('English compiled prompt'));
    expect(screen.getByLabelText('生成中文提示词')).toHaveValue('中文镜像译文');
    expect(screen.queryByRole('button', { name: /运行前预检/ })).toBeNull();

    // Edit Chinese -> syncs English via translate endpoint
    await userEvent.clear(screen.getByLabelText('生成中文提示词'));
    await userEvent.type(screen.getByLabelText('生成中文提示词'), '新的中文画面');
    await waitFor(() => expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toBe('Translated English prompt'), { timeout: 3000 });

    await userEvent.click(screen.getByRole('button', { name: /提交到 tela 生成/ }));
    await waitFor(() => expect(calls.some(c => c.method === 'POST' && c.url === '/tela/jobs')).toBe(true));
    const post = calls.find(c => c.method === 'POST' && c.url === '/tela/jobs')!;
    const body = post.body as { shot_id: string; confirm_local_gpu: boolean; overrides: Record<string, unknown> };
    expect(body.shot_id).toBe('s1');
    expect(body.confirm_local_gpu).toBe(true);
    expect(body.overrides.mode).toBe('auto');
    expect(body.overrides.prompt).toBe('Translated English prompt');
    expect(calls.some(c => c.url === '/tela/preflight')).toBe(false);

    await screen.findByText(/tela_job-123_t2va\.mp4/);
  });

  it('uses storyboard reference images automatically in ref2va mode without a manual path input', async () => {
    const calls = mockFetch({
      'GET /tela/status': { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'external', version: '0.5.26', gpu: 'RTX 3060', vram_loaded: false, jobs_in_progress: 0, jobs_queued: 0, renders: 0, models: [], message: '在线', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'GET /shots/s1/reference-images': { items: [] },
      'GET /gpu/status': { tela: { online: true }, comfyui: { online: false } },
      'GET /shots/s1/compiled-prompt': { prompt: 'English prompt', plain_english: 'English prompt', cn: '中文', has_visual_en: true },
      'POST /tela/jobs': () => ({ id: 'j2', project_id: 'p1', shot_id: 's1', mode: 'ref2va', remote_video_id: 'vid_1', status: 'running', progress: 0, compiled_prompt_text: 'English prompt', error_message: null, created_at: '2026-12-31', result_files: [] }),
      'GET /tela/jobs': { items: [] },
    });
    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByLabelText('画面尺寸档位');
    await userEvent.selectOptions(screen.getByLabelText('生成模式'), 'ref2va');
    // Manual reference path input/hint was removed: the backend uses the shot's storyboard reference images (first 3)
    expect(screen.queryByLabelText('参考图路径')).toBeNull();
    expect(screen.queryByText(/手动参考图路径/)).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: /提交到 tela 生成/ }));
    await waitFor(() => expect(calls.some(c => c.method === 'POST' && c.url === '/tela/jobs')).toBe(true));
    const post = calls.find(c => c.method === 'POST' && c.url === '/tela/jobs')!;
    const ov = (post.body as { overrides: Record<string, unknown> }).overrides;
    expect(ov.mode).toBe('ref2va');
    expect(ov.refs).toBeUndefined();
  });
});

describe('TelaPanel size dropdown and compact prompt area', () => {
  it('offers 9:16 resolution options and reveals custom input when clicking 自定义尺寸', async () => {
    localStorage.clear();
    mockFetch({
      'GET /tela/status': { online: false, base_url: 'http://127.0.0.1:8765', message: '离线' },
      'GET /tela/jobs': { items: [] },
      'GET /gpu/status': { tela: { online: false }, comfyui: { online: false } },
      'GET /shots/s1/reference-images': { items: [] },
      'GET /shots/s1/compiled-prompt': { prompt: 'subject_definitions:\n<Subject 1>: cat', plain_english: 'cat', cn: '猫', has_visual_en: true },
      'POST /prompts/translate': { chinese: '猫', english: 'cat', used_llm: true },
    });
    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    const sel = await screen.findByLabelText('画面尺寸档位') as HTMLSelectElement;
    const vals = Array.from(sel.options).map(o => o.value);
    expect(vals).toContain('352x640');
    expect(vals).toContain('704x1280');
    expect(vals).toContain('736x1312');
    expect(vals).toContain('1088x1920');
    expect(screen.queryByLabelText('自定义尺寸')).toBeNull();
    fireEvent.change(sel, { target: { value: '__custom' } });
    const ci = screen.getByLabelText('自定义尺寸') as HTMLInputElement;
    expect(ci).toBeInTheDocument();
    // Select remains '__custom' and input is editable
    expect(sel.value).toBe('__custom');
    fireEvent.change(ci, { target: { value: '832x1472' } });
    expect(ci.value).toBe('832x1472');
    expect(localStorage.getItem('cinepilot_tela_size')).toBe('832x1472');
  });
});

describe('TelaPanel GPU row and tela address merged', () => {
  it('renders the tela address input inside the GPU coordination row', async () => {
    localStorage.clear();
    mockFetch({
      'GET /tela/status': { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'external', version: '0.5.26', gpu: 'RTX 3060', vram_loaded: false, jobs_in_progress: 0, jobs_queued: 0, renders: 0, models: [], message: '在线', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'GET /tela/jobs': { items: [] },
      'GET /gpu/status': { tela: { online: true }, comfyui: { offline: true, online: false } },
      'GET /shots/s1/reference-images': { items: [] },
      'GET /shots/s1/compiled-prompt': { prompt: 'English prompt', plain_english: 'English prompt', cn: '中文', has_visual_en: true },
      'POST /prompts/translate': { chinese: '中文', english: 'English prompt', used_llm: true },
    });
    const { container } = render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    const input = await screen.findByLabelText('tela 服务地址');
    const gpuTitle = await screen.findByText(/GPU 显存协调/);
    // 同一个面板、同一行容器内：地址输入紧跟 GPU 显存协调一行
    const panel = gpuTitle.closest('.panel');
    expect(panel).not.toBeNull();
    expect(panel?.contains(input)).toBe(true);
    const gpuRow = gpuTitle.closest('.row');
    expect(gpuRow?.contains(input)).toBe(true);
    expect(gpuRow?.querySelectorAll('.panel').length).toBe(0);
    // tela 的「刷新」按钮也在同一行，不再被挤到下一行
    const telaRefresh = screen.getByRole('button', { name: '刷新' });
    expect(gpuRow?.contains(telaRefresh)).toBe(true);
    // 不再有独立的 tela 状态面板
    expect(container.querySelector('.telaStatusCompact')).toBeNull();
    // 该行仍保留 GPU 操作按钮
    expect(screen.getByRole('button', { name: '释放空闲显存' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '刷新显存' })).toBeInTheDocument();
  });
});

describe('TelaPanel video output directory', () => {
  it('lets the user pick an output folder and sends it with the submit', async () => {
    localStorage.clear();
    const calls = mockFetch({
      'GET /tela/status': { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'external', version: '0.5.26', gpu: 'RTX 3060', vram_loaded: false, jobs_in_progress: 0, jobs_queued: 0, renders: 0, models: [], message: '在线', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'GET /tela/jobs': { items: [] },
      'GET /tela/output-dir': { default_path: 'D:/CinePilot/backend/data/tela_outputs' },
      'POST /tela/pick-output-dir': { path: 'D:/我的视频/输出' },
      'GET /gpu/status': { tela: { online: true }, comfyui: { online: false } },
      'GET /shots/s1/reference-images': { items: [] },
      'GET /shots/s1/compiled-prompt': { prompt: 'English prompt', plain_english: 'English prompt', cn: '中文', has_visual_en: true },
      'POST /prompts/translate': { chinese: '中文', english: 'English prompt', used_llm: true },
      'POST /tela/jobs': { id: 'j-out', project_id: 'p1', shot_id: 's1', mode: 't2va', remote_video_id: 'vid_1', status: 'running', progress: 0, compiled_prompt_text: '', error_message: null, created_at: '2027-01-01', result_files: [], output_dir: 'D:/我的视频/输出' },
    });
    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    const input = await screen.findByLabelText('视频输出路径') as HTMLInputElement;
    await waitFor(() => expect(input.placeholder).toBe('D:/CinePilot/backend/data/tela_outputs'));
    expect(input.value).toBe('');
    await userEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
    await waitFor(() => expect(input.value).toBe('D:/我的视频/输出'));
    expect(localStorage.getItem('cinepilot_tela_output_dir')).toBe('D:/我的视频/输出');
    expect(calls.some(c => c.method === 'POST' && c.url === '/tela/pick-output-dir')).toBe(true);

    await userEvent.click(screen.getByRole('button', { name: /提交到 tela 生成/ }));
    await waitFor(() => expect(calls.some(c => c.method === 'POST' && c.url === '/tela/jobs')).toBe(true));
    const post = calls.find(c => c.method === 'POST' && c.url === '/tela/jobs')!;
    expect((post.body as { output_dir?: string }).output_dir).toBe('D:/我的视频/输出');

    // 「默认」按钮清空自定义路径，恢复后端默认目录
    await userEvent.click(screen.getByRole('button', { name: '默认' }));
    expect(input.value).toBe('');
    expect(localStorage.getItem('cinepilot_tela_output_dir')).toBeNull();
    localStorage.clear();
  });
});

describe('TelaPanel reminder restore hint placement', () => {
  it('renders the "不再提醒 / 恢复提醒" line right after the submit button', async () => {
    localStorage.clear();
    localStorage.setItem('cinepilot_tela_skip_gpu_confirm', '1');
    mockFetch({
      'GET /tela/status': { online: false, base_url: 'http://127.0.0.1:8765', message: '离线' },
      'GET /tela/jobs': { items: [] },
      'GET /gpu/status': { tela: { online: false }, comfyui: { online: false } },
      'GET /shots/s1/reference-images': { items: [] },
      'GET /shots/s1/compiled-prompt': { prompt: 'English prompt', plain_english: 'English prompt', cn: '中文', has_visual_en: true },
      'POST /prompts/translate': { chinese: '中文', english: 'English prompt', used_llm: true },
    });
    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    const submitBtn = await screen.findByRole('button', { name: /提交到 tela 生成/ });
    const restore = await screen.findByRole('button', { name: '恢复提醒' });
    expect(restore.parentElement?.textContent).toContain('已开启「提交本地视频不再提醒」');
    expect(submitBtn.compareDocumentPosition(restore) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await userEvent.click(restore);
    await waitFor(() => expect(screen.queryByRole('button', { name: '恢复提醒' })).toBeNull());
    localStorage.clear();
  });
});
