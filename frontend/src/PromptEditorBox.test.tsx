import React from 'react';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PromptEditorBox } from './PromptEditorBox';

afterEach(() => {
  cleanup();
  delete (window as unknown as Record<string, unknown>).Translator;
});

describe('PromptEditorBox browser local translation fallback', () => {
  it('falls back to window.Translator when backend LLM is not configured (en2cn)', async () => {
    const translateMock = vi.fn(async (t: string) => `【浏览器译文】${t}`);
    (window as unknown as Record<string, unknown>).Translator = {
      availability: vi.fn(async () => 'available'),
      create: vi.fn(async () => ({ translate: translateMock, destroy: vi.fn() })),
    };
    const api = vi.fn(async (path: string) => {
      if (path.startsWith('/shots/')) return { prompt: 'Wide shot of a horse on grassland' };
      return { chinese: '【镜头画面中文描述】Wide shot...', used_llm: false };
    });
    render(<PromptEditorBox api={api as never} shotId="s1" actionText="马在草原" compileUrl="/shots/s1/compiled-prompt" onPromptChange={() => {}} />);
    await waitFor(() => {
      expect((screen.getByLabelText('生成中文提示词') as HTMLTextAreaElement).value).toBe('【浏览器译文】Wide shot of a horse on grassland');
    });
    expect(translateMock).toHaveBeenCalledWith('Wide shot of a horse on grassland');
    expect(screen.getByText(/浏览器本地翻译（无需大模型）/)).toBeTruthy();
  });
});
