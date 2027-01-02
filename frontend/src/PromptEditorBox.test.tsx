import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PromptEditorBox } from './PromptEditorBox';

afterEach(() => {
  cleanup();
  localStorage.clear();
  delete (window as unknown as Record<string, unknown>).Translator;
});

describe('生成视频提示词加载', () => {
  const visual = 'The subject slowly raises their head and turns toward the doorway.';

  it('先显示镜头已保存的提示词，再显示引擎编译结果', async () => {
    let finish!: (value: unknown) => void;
    const compiled = new Promise(resolve => { finish = resolve; });
    const api = vi.fn(async (path: string) => path.startsWith('/shots/') ? compiled : { chinese: '中文译文', used_llm: true });
    render(<PromptEditorBox api={api as never} shotId="s1" actionText="抬头" initialVisual={visual}
      compileUrl="/shots/s1/compiled-prompt" onPromptChange={() => {}} />);
    await waitFor(() => expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toBe(visual));
    finish({ prompt: 'integrated_multimodal_description: ' + visual, has_visual_en: true });
    await waitFor(() => expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toContain('integrated_multimodal_description:'));
  });

  it('加载失败时保留已保存文本并提供重试', async () => {
    const api = vi.fn(async () => { throw new Error('offline'); });
    render(<PromptEditorBox api={api as never} shotId="s1" actionText="抬头" initialVisual={visual}
      compileUrl="/shots/s1/compiled-prompt" onPromptChange={() => {}} />);
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
    expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toBe(visual);
    expect(screen.getByRole('button', { name: '重新加载' })).toBeTruthy();
  });

  it('未生成时显示操作提示和镜头描述', async () => {
    const api = vi.fn(async () => ({ prompt: '', has_visual_en: false }));
    render(<PromptEditorBox api={api as never} shotId="s1" actionText="抬头" compileUrl="/shots/s1/compiled-prompt" onPromptChange={() => {}} />);
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('保存并生成提示词'));
    expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toBe('');
  });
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

describe('PromptEditorBox draft persistence and save button', () => {
  it('restores saved draft after unmount/remount and saves to shot via button', async () => {
    localStorage.clear();
    const saved: { en: string; cn: string }[] = [];
    const api = vi.fn(async (path: string) => {
      if (path.startsWith('/shots/')) return { prompt: 'Compiled default English' };
      return { chinese: '编译默认中文', english: 'Compiled default English', used_llm: true };
    });
    const props = { api: api as never, shotId: 's1', actionText: '动作', compileUrl: '/shots/s1/compiled-prompt', onPromptChange: () => {}, onSaveToShot: (en: string, cn: string) => { saved.push({ en, cn }); } };
    const { fireEvent, cleanup } = await import('@testing-library/react');
    const { unmount } = render(<PromptEditorBox {...props} />);
    await waitFor(() => expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toBe('Compiled default English'));
    fireEvent.change(screen.getByLabelText('生成英文提示词'), { target: { value: 'Custom edited English prompt' } });
    expect(localStorage.length).toBeGreaterThan(0);
    unmount();
    render(<PromptEditorBox {...props} />);
    await waitFor(() => expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toBe('Custom edited English prompt'));
    fireEvent.click(screen.getByRole('button', { name: /修改后保存提示词到镜头/ }));
    await waitFor(() => expect(saved.length).toBe(1));
    cleanup();
  });

  it('restores an English-only draft and still translates the empty Chinese box', async () => {
    localStorage.clear();
    const compileUrl = '/shots/s1/compiled-prompt';
    localStorage.setItem(`cinepilot_prompt_draft:s1:${compileUrl}:v3`, JSON.stringify({ en: 'Cached English prompt', cn: '' }));
    const api = vi.fn(async (path: string) => {
      if (path.startsWith('/shots/')) return { prompt: 'Server compiled prompt' };
      return { chinese: '缓存英文的中文译文', used_llm: true };
    });
    render(<PromptEditorBox api={api as never} shotId="s1" actionText="动作" compileUrl={compileUrl} onPromptChange={() => {}} />);
    await waitFor(() => expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toBe('Cached English prompt'));
    await waitFor(() => expect((screen.getByLabelText('生成中文提示词') as HTMLTextAreaElement).value).toBe('缓存英文的中文译文'));
    cleanup();
  });

  it('translates when clicking the Chinese textarea after an earlier translation failure', async () => {
    localStorage.clear();
    let fail = true;
    const api = vi.fn(async (path: string) => {
      if (path.startsWith('/shots/')) return { prompt: 'Wide shot of a horse' };
      if (fail) { fail = false; throw new Error('network down'); }
      return { chinese: '马在草原上的远景镜头', used_llm: true };
    });
    render(<PromptEditorBox api={api as never} shotId="s1" actionText="马在草原" compileUrl="/shots/s1/compiled-prompt" onPromptChange={() => {}} />);
    await waitFor(() => expect((screen.getByLabelText('生成英文提示词') as HTMLTextAreaElement).value).toBe('Wide shot of a horse'));
    await waitFor(() => expect(screen.getByText(/自动翻译失败/)).toBeTruthy());
    expect((screen.getByLabelText('生成中文提示词') as HTMLTextAreaElement).value).toBe('');
    fireEvent.focus(screen.getByLabelText('生成中文提示词'));
    await waitFor(() => expect((screen.getByLabelText('生成中文提示词') as HTMLTextAreaElement).value).toBe('马在草原上的远景镜头'));
    cleanup();
  });
});
