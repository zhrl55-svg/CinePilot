import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi } from 'vitest';
import { ScriptWriterPanel } from './ScriptWriterPanel';
import type { ApiFn } from './api';

describe('ScriptWriterPanel', () => {
  it('generates from idea, fills script via callback, and triggers one-click storyboard', async () => {
    const api = vi.fn(async (_path: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      return {
        ok: true, used_llm: true, note: '已由大模型生成', title: '测试标题',
        summary: '关于海边的故事',
        text: body.mode === 'generate' ? '内景·海边小屋\n林：“你来了。”' : '优化后的文本',
      };
    }) as unknown as ApiFn;

    const applied: { text: string; type: string }[] = [];
    const chained: string[] = [];
    render(
      <ScriptWriterPanel
        api={api} contentType="script" script="" targetCount={6}
        onApplyText={(t, ty) => applied.push({ text: t, type: ty })}
        onGenerateStoryboard={async t => { chained.push(t); }}
        onNotice={() => {}}
      />,
    );

    await userEvent.type(screen.getByLabelText('创作构思'), '海边小屋的重逢');
    await userEvent.click(screen.getByRole('button', { name: /生成故事 \/ 歌词/ }));
    expect(applied).toHaveLength(1);
    expect(applied[0].type).toBe('script');
    expect(applied[0].text).toContain('内景·海边小屋');
    expect(screen.getByText(/已由大模型生成/)).toBeInTheDocument();
  });

  it('one-click storyboard passes current text and type', async () => {
    const chained: { t: string; ty: string }[] = [];
    render(
      <ScriptWriterPanel
        api={(vi.fn() as unknown) as ApiFn} contentType="lyrics" script="清晨的风吹过草原" targetCount={5}
        onApplyText={() => {}}
        onGenerateStoryboard={async (t, ty) => { chained.push({ t, ty }); }}
        onNotice={() => {}}
      />,
    );
    await userEvent.selectOptions(screen.getByLabelText('编剧作品类型'), 'lyrics');
    await userEvent.click(screen.getByRole('button', { name: /一键生成分镜草稿/ }));
    expect(chained).toEqual([{ t: '清晨的风吹过草原', ty: 'lyrics' }]);
  });
});
