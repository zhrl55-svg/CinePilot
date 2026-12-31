import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi } from 'vitest';
import { ScriptWriterPanel } from './ScriptWriterPanel';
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
        api={api} contentType="script" script=""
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
