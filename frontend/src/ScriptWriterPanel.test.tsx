import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi } from 'vitest';
import { ScriptWriterPanel, ScriptOptimizeBar } from './ScriptWriterPanel';
import type { ApiFn } from './api';

describe('ScriptWriterPanel', () => {
  it('generates from idea and fills script via callback without duplicating storyboard button', async () => {
    const api = vi.fn(async (_path: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      return {
        ok: true, used_llm: true, note: '已由大模型生成', title: '测试标题',
        summary: '关于海边的故事',
        text: body.mode === 'generate' ? '内景·海边小屋\n林：“你来了。”' : '优化后的文本',
      };
    }) as unknown as ApiFn;

    const applied: { text: string; type: string }[] = [];
    render(
      <ScriptWriterPanel
        api={api} contentType="script"
        onApplyText={(t, ty) => applied.push({ text: t, type: ty })}
        onNotice={() => {}}
      />,
    );

    await userEvent.type(screen.getByLabelText('创作构思'), '海边小屋的重逢');
    await userEvent.click(screen.getByRole('button', { name: /生成故事 \/ 歌词/ }));
    expect(applied).toHaveLength(1);
    expect(applied[0].type).toBe('script');
    expect(applied[0].text).toContain('内景·海边小屋');
    expect(screen.getByText(/已由大模型生成/)).toBeInTheDocument();
    expect(screen.queryByText(/一键生成分镜草稿/)).toBeNull();
  });

});

describe('ScriptOptimizeBar (in script input panel)', () => {
  it('expands instruction box and optimizes current script text', async () => {
    const calls: string[] = [];
    const api = (async (_p: string, init?: RequestInit) => {
      calls.push(String(init?.body));
      return { ok: true, used_llm: true, note: '已优化', text: '改写后的新歌词' };
    }) as unknown as ApiFn;
    const { render: r2 } = await import('@testing-library/react');
    const applied: string[] = [];
    r2(React.createElement(ScriptOptimizeBar, { api, script: '原始歌词', contentType: 'lyrics', onApplyText: (t) => applied.push(t), onNotice: () => {} }));
    await userEvent.click(screen.getByRole('button', { name: /优化 \/ 润色现有文本/ }));
    await userEvent.type(screen.getByLabelText('优化要求'), '更押韵');
    await userEvent.click(screen.getByRole('button', { name: /确认优化并替换上方文本/ }));
    expect(applied).toEqual(['改写后的新歌词']);
    expect(calls[0]).toContain('"mode":"optimize"');
  });
});

describe('Script input without a project selected', () => {
  it('keeps storyboard button enabled when text exists and offers project creation picker', async () => {
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/projects')) {
        return new Response(JSON.stringify([{ id: 'p1', name: '已有项目', project_type: 'music_video', aspect_ratio: '16:9', target_duration_ms: 30000, language: 'zh-CN', status: 'draft', revision: 1 }]), { status: 200 });
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    }) as unknown as typeof fetch;
    const { render: r2 } = await import('@testing-library/react');
    const { App } = await import('./App');
    r2(React.createElement(App, { initialProjectId: undefined }));
    await userEvent.click((await screen.findAllByRole('button', { name: /AI 导演/ }))[0]);
    const ta = await screen.findByPlaceholderText(/夜晚，城市灯光/);
    await userEvent.type(ta, '月光爬上旧院墙，照见娘亲补衣裳');
    const btn = screen.getByRole('button', { name: /生成 AI 分镜草稿（保留现有）/ }) as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    await userEvent.click(btn);
    await screen.findByText(/当前还没打开项目/);
    expect(screen.getByRole('button', { name: /一键新建项目并继续/ })).toBeInTheDocument();
  });
});
