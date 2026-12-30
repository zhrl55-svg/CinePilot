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
  action: '女主站在雨后的霓虹街头抬头望天', narrative_purpose: '', director_notes: '', version: 1,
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
    expect(screen.getByText('○ 离线')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /后台启动 tela serve（无窗口）/ }));
    await screen.findByText(/CinePilot 后台进程 \(PID 777\)/);
    expect(screen.getByText(/权重未加载（懒加载）/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /停止后台 tela serve/ })).toBeInTheDocument();
  });

  it('runs preflight, submits a confirmed job and shows finished video', async () => {
    let jobs: unknown[] = [];
    const calls = mockFetch({
      'GET /tela/status': { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'external', version: '0.5.26', gpu: 'RTX 3060', vram_loaded: true, vram_free_mb: 3000, jobs_in_progress: 0, jobs_queued: 0, renders: 1, models: ['minimax-h3-fl2va-int4.safetensors'], message: '在线', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'GET /shots/s1/reference-images': { items: [] },
      'POST /tela/preflight': { ok: true, summary: '预检通过', checks: [{ key: 'request', label: '请求参数', ok: true, detail: 't2va · 1312x736 · 73 帧' }], warnings: [], request_preview: { model: 'minimax-h3-fl2va-int4.safetensors', frames: 73 }, compiled_prompt_text: 'subject_definitions:\n<Subject 1>: test', computed_frames: 73, mode: 't2va' },
      'POST /tela/jobs': () => {
        jobs = [{ id: 'job-12345678', project_id: 'p1', shot_id: 's1', mode: 't2va', remote_video_id: 'vid_abc', status: 'succeeded', progress: 100, compiled_prompt_text: 'subject_definitions: test', error_message: null, created_at: '2026-12-30T10:00:00Z', result_files: [{ filename: 'tela_job-123_t2va.mp4', local_path: 'D:/CinePilot/backend/data/tela_outputs/p1/job-12345678/tela_job-123_t2va.mp4', media_type: 'video/mp4', kind: 'video', download_url: '/api/v1/tela/jobs/job-12345678/files/tela_job-123_t2va.mp4' }] }];
        return jobs[0];
      },
      'GET /tela/jobs': () => ({ items: jobs }),
    });

    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByText('● 在线');
    expect((screen.getByLabelText(/不修改时由后端自动编译/) as HTMLTextAreaElement).value).toContain('女主站在雨后的霓虹街头');

    await userEvent.click(screen.getByRole('button', { name: /运行前预检/ }));
    await screen.findByText('✅ 预检通过');
    expect(screen.getByText(/t2va · 1312x736 · 73 帧/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /提交到 tela 生成/ }));
    await waitFor(() => expect(calls.some(c => c.method === 'POST' && c.url === '/tela/jobs')).toBe(true));
    const post = calls.find(c => c.method === 'POST' && c.url === '/tela/jobs')!;
    const body = post.body as { shot_id: string; confirm_local_gpu: boolean; overrides: Record<string, unknown> };
    expect(body.shot_id).toBe('s1');
    expect(body.confirm_local_gpu).toBe(true);
    expect(body.overrides.mode).toBe('auto');
    expect(body.overrides.use_h3_template).toBe(true);
    expect(body.overrides.audio).toBe('generate');
    expect(body.overrides.prompt).toBeUndefined(); // unedited text -> backend compiles the English H3 template

    await screen.findByText(/tela_job-123_t2va\.mp4/);
    expect(screen.getByText('已完成')).toBeInTheDocument();
  });

  it('sends reference image paths in ref2va mode', async () => {
    const calls = mockFetch({
      'GET /tela/status': { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'external', version: '0.5.26', gpu: 'RTX 3060', vram_loaded: false, jobs_in_progress: 0, jobs_queued: 0, renders: 0, models: [], message: '在线', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'POST /tela/preflight': { ok: false, summary: '预检未通过：参考图生视频需要参考图', checks: [], warnings: [], request_preview: {}, compiled_prompt_text: '', computed_frames: null, mode: 'ref2va' },
      'GET /tela/jobs': { items: [] },
    });
    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByText('● 在线');
    await userEvent.selectOptions(screen.getByLabelText('生成模式'), 'ref2va');
    fireEvent.change(screen.getByLabelText('参考图路径'), { target: { value: 'D:/pics/a.png\nD:/pics/b.png' } });
    await userEvent.click(screen.getByRole('button', { name: /运行前预检/ }));
    await waitFor(() => expect(calls.some(c => c.url === '/tela/preflight')).toBe(true));
    const pf = calls.find(c => c.url === '/tela/preflight')!;
    const ov = (pf.body as { overrides: Record<string, unknown> }).overrides;
    expect(ov.mode).toBe('ref2va');
    expect(ov.refs).toEqual(['D:/pics/a.png', 'D:/pics/b.png']);
  });
});

describe('TelaPanel size selector & auto reference mode', () => {
  it('shows selected size directly in the dropdown without a separate override box', async () => {
    mockFetch({
      'GET /tela/status': { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'external', version: '0.6.3', gpu: 'RTX 3060', vram_loaded: false, jobs_in_progress: 0, jobs_queued: 0, renders: 0, models: [], message: '在线', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'GET /shots/s1/reference-images': { items: [] },
      'GET /tela/jobs': { items: [] },
    });
    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByText('● 在线');
    const sel = screen.getByLabelText('画面尺寸档位') as HTMLSelectElement;
    await userEvent.selectOptions(sel, '640x352');
    expect(sel.value).toBe('640x352');
    expect(screen.queryByText(/覆盖尺寸/)).toBeNull();
  });

  it('detects last_frame reference image on the selected shot and explains Auto uses FL2VA', async () => {
    mockFetch({
      'GET /tela/status': { online: true, ready: true, base_url: 'http://127.0.0.1:8765', source: 'external', version: '0.6.3', gpu: 'RTX 3060', vram_loaded: false, jobs_in_progress: 0, jobs_queued: 0, renders: 0, models: [], message: '在线', paths: { tela_exe: 'tela.exe', tela_exe_found: true, models_dir: 'D:/tela/models', models_dir_found: true, api_key_configured: true } },
      'GET /shots/s1/reference-images': { items: [{ role: 'last_frame', original_name: 'ending.png' }] },
      'GET /tela/jobs': { items: [] },
    });
    render(<TelaPanel api={createApi()} project={PROJECT} shots={[SHOT]} confirmFn={() => true} onNotice={() => {}} />);
    await screen.findByText(/自动识别 → 首尾帧模式 FL2VA/);
    expect(screen.getByText(/尾帧：ending\.png/)).toBeInTheDocument();
  });
});
