import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';

function mockBackend(available: boolean, postStatus = 202) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.endsWith('/system/shutdown')) {
      if (init?.method === 'POST') {
        return new Response(JSON.stringify(postStatus === 202 ? { requested: true } :
          { error: { code: 'SHUTDOWN_BLOCKED', message: '仍有任务正在处理' } }), { status: postStatus });
      }
      return new Response(JSON.stringify({ available }), { status: 200 });
    }
    return new Response(JSON.stringify(url.includes('/model-versions') ? { items: [] } : []), { status: 200 });
  }));
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

describe('退出后端按钮', () => {
  it('确认后发送退出请求并显示退出页面', async () => {
    const calls = mockBackend(true);
    render(<App confirmFn={() => true} />);
    await userEvent.click(screen.getByRole('button', { name: '退出后端' }));
    await screen.findByRole('heading', { name: 'CinePilot 正在退出' });
    const post = calls.find(c => c.url.endsWith('/system/shutdown') && c.init?.method === 'POST');
    expect(post?.init?.headers).toMatchObject({ 'X-CinePilot-Control': 'shutdown' });
    expect(JSON.parse(String(post?.init?.body))).toEqual({ confirm: true });
  });

  it('取消确认时不发送退出请求', async () => {
    const calls = mockBackend(true);
    const confirmFn = vi.fn(() => false);
    render(<App confirmFn={confirmFn} />);
    await userEvent.click(screen.getByRole('button', { name: '退出后端' }));
    await waitFor(() => expect(confirmFn).toHaveBeenCalled());
    expect(calls.some(c => c.url.endsWith('/system/shutdown') && c.init?.method === 'POST')).toBe(false);
  });

  it('旧启动方式会提示重新启动', async () => {
    const calls = mockBackend(false);
    render(<App confirmFn={() => true} />);
    await userEvent.click(screen.getByRole('button', { name: '退出后端' }));
    await screen.findByText(/当前后端未使用 CinePilot 启动器/);
    expect(calls.some(c => c.url.endsWith('/system/shutdown') && c.init?.method === 'POST')).toBe(false);
  });

  it('存在运行任务时显示后端拒绝原因', async () => {
    mockBackend(true, 409);
    render(<App confirmFn={() => true} />);
    await userEvent.click(screen.getByRole('button', { name: '退出后端' }));
    await screen.findByText(/仍有任务正在处理/);
    expect(screen.queryByRole('heading', { name: 'CinePilot 正在退出' })).toBeNull();
  });
});
