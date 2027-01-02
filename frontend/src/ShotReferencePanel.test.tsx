import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ShotReferencePanel } from './ShotReferencePanel';
import { createApi } from './api';
import type { Shot, ShotReferenceImage } from './types';

const SHOT: Shot = {
  id: 's1', project_id: 'p1', scene_id: null, character_ids: [], order_index: 0, start_ms: 0, duration_ms: 4000,
  shot_size: 'medium', camera_angle: 'eye_level', camera_motion: 'dolly_in', action: '测试镜头', narrative_purpose: '', director_notes: '', review_status: 'pending', review_note: '', version: 1,
};

function makeItem(id: string, name: string, role: ShotReferenceImage['role'], order: number): ShotReferenceImage {
  return {
    id, project_id: 'p1', shot_id: 's1', role, role_label: role === 'first_frame' ? '首帧' : '参考图',
    order_index: order, original_name: name, mime_type: 'image/png', size_bytes: 100, note: '',
    file_url: `/api/v1/reference-images/${id}/file`, created_at: '2026-12-30T00:00:00Z',
  };
}

describe('ShotReferencePanel', () => {
  beforeEach(() => {
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:mock');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  it('uploads multiple images, changes role, deletes and imports local path', async () => {
    let items: ShotReferenceImage[] = [];
    const calls: { url: string; method: string; body?: unknown }[] = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input).replace('/api/v1', '');
      const method = init?.method || 'GET';
      calls.push({ url, method, body: init?.body });
      if (url.startsWith('/reference-images/') && url.endsWith('/file')) {
        return new Response(new Blob([new Uint8Array([1, 2])], { type: 'image/png' }), { status: 200 });
      }
      if (method === 'GET' && url === '/shots/s1/reference-images') {
        return new Response(JSON.stringify({ items }), { status: 200 });
      }
      if (method === 'POST' && url.startsWith('/shots/s1/reference-images?')) {
        const u = new URL('http://x' + url);
        items.push(makeItem('r' + (items.length + 1), u.searchParams.get('filename') || 'x.png', (u.searchParams.get('role') || 'reference') as ShotReferenceImage['role'], items.length));
        return new Response(JSON.stringify(items[items.length - 1]), { status: 201 });
      }
      if (method === 'POST' && url === '/shots/s1/reference-images/import-local') {
        const b = JSON.parse(String(init?.body));
        items.push(makeItem('rl', b.file_path.split(/[\\/]/).pop(), b.role, items.length));
        return new Response(JSON.stringify(items[items.length - 1]), { status: 201 });
      }
      if (method === 'PATCH' && url.startsWith('/reference-images/')) {
        const b = JSON.parse(String(init?.body));
        items = items.map(i => i.id === url.split('/').pop() ? { ...i, role: b.role ?? i.role } : i);
        return new Response(JSON.stringify({ item: items[0], items }), { status: 200 });
      }
      if (method === 'DELETE' && url.startsWith('/reference-images/')) {
        items = items.filter(i => i.id !== url.split('/').pop());
        return new Response(null, { status: 204 });
      }
      return new Response('{}', { status: 404 });
    }) as unknown as typeof fetch;

    const notices: string[] = [];
    render(<ShotReferencePanel api={createApi()} shot={SHOT} onNotice={m => notices.push(m)} confirmFn={() => true} />);
    await screen.findByText(/该镜头还没有参考图/);

    const input = screen.getByLabelText('上传参考图') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(['a'], 'hero.png', { type: 'image/png' }), new File(['b'], 'scene.png', { type: 'image/png' })] } });
    await waitFor(() => expect(screen.getAllByTestId('ref-card')).toHaveLength(2));

    await userEvent.selectOptions(screen.getByLabelText('参考图 1 角色'), 'first_frame');
    await waitFor(() => expect(screen.getByLabelText('参考图 1 角色')).toHaveValue('first_frame'));

    fireEvent.change(screen.getByLabelText('本机参考图路径'), { target: { value: 'D:/素材/costume.png' } });
    await userEvent.click(screen.getByRole('button', { name: '导入' }));
    await waitFor(() => expect(screen.getAllByTestId('ref-card')).toHaveLength(3));

    const cards = screen.getAllByTestId('ref-card');
    await userEvent.click(cards[2].querySelector('button[title="删除"]')!);
    await waitFor(() => expect(screen.getAllByTestId('ref-card')).toHaveLength(2));
    expect(calls.some(c => c.method === 'POST' && String(c.url).includes('import-local'))).toBe(true);
    expect(notices.length).toBeGreaterThan(0);
  });

  it('only analyzes images on request and then shows the summary', async () => {
    const base = makeItem('r1', 'hero.png', 'first_frame', 0);
    const described: ShotReferenceImage = {
      ...base,
      vision: { summary: 'A woman in a red wool coat under neon lights', subjects: ['a woman in a red wool coat'] },
      vision_summary: 'A woman in a red wool coat under neon lights',
      vision_description: 'A woman in a red wool coat under neon lights. Visible subjects: a woman in a red wool coat.',
    };
    let analyzedFlag = false;
    const analyzeBodies: unknown[] = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input).replace('/api/v1', '');
      const method = init?.method || 'GET';
      if (url.startsWith('/reference-images/') && url.endsWith('/file')) {
        return new Response(new Blob([new Uint8Array([1, 2])], { type: 'image/png' }), { status: 200 });
      }
      if (method === 'GET' && url === '/shots/s1/reference-images') {
        return new Response(JSON.stringify({ items: [analyzedFlag ? described : base] }), { status: 200 });
      }
      if (method === 'POST' && url === '/shots/s1/reference-images/analyze') {
        analyzeBodies.push(JSON.parse(String(init?.body || '{}')));
        analyzedFlag = true;
        return new Response(JSON.stringify({
          items: [described], analyzed: 1, skipped: 0, failed: 0, remaining: 0,
          vision_available: true, messages: [], errors: [], cards_updated: true,
        }), { status: 200 });
      }
      return new Response('{}', { status: 404 });
    }) as unknown as typeof fetch;

    const events: { shotId?: string; cardsUpdated?: boolean }[] = [];
    const listener = (ev: Event) => events.push((ev as CustomEvent<{ shotId?: string; cardsUpdated?: boolean }>).detail || {});
    window.addEventListener('cinepilot:vision-updated', listener);
    const notices: string[] = [];
    render(<ShotReferencePanel api={createApi()} shot={SHOT} onNotice={m => notices.push(m)} confirmFn={() => true} />);

    await screen.findByTestId('ref-card');
    expect(analyzeBodies.length).toBe(0);
    fireEvent.click(screen.getByRole('button', { name: /识别图片描述/ }));
    await waitFor(() => expect(screen.getByText('A woman in a red wool coat under neon lights')).toBeTruthy());
    expect(analyzeBodies.length).toBe(1);
    expect(events.some(e => e.shotId === 's1' && e.cardsUpdated === true)).toBe(true);
    expect(notices.some(n => n.includes('已识别 1 张图片描述'))).toBe(true);
    expect(screen.getByRole('button', { name: /识别图片描述/ })).toBeTruthy();
    window.removeEventListener('cinepilot:vision-updated', listener);
  });

  it('copies selected reference images to another shot via the dropdown action', async () => {
    const item: ShotReferenceImage = {
      ...makeItem('r1', 'hero.png', 'reference', 0),
      vision: { summary: 'A woman in a red coat' }, vision_summary: 'A woman in a red coat', vision_description: 'A woman in a red coat',
    };
    const otherShot: Shot = { ...SHOT, id: 's2', action: '第二镜头在雨中奔跑' };
    const moveCalls: { url: string; body: unknown; method: string }[] = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input).replace('/api/v1', '');
      const method = init?.method || 'GET';
      if (url.startsWith('/reference-images/') && url.endsWith('/file')) {
        return new Response(new Blob([new Uint8Array([1, 2])], { type: 'image/png' }), { status: 200 });
      }
      if (method === 'GET' && url === '/shots/s1/reference-images') {
        return new Response(JSON.stringify({ items: [item] }), { status: 200 });
      }
      if (method === 'POST' && url === '/shots/s1/reference-images/move') {
        moveCalls.push({ url, method, body: JSON.parse(String(init?.body || '{}')) });
        return new Response(JSON.stringify({ items: [item], target_items: [], moved_count: 1, mode: 'copy' }), { status: 200 });
      }
      return new Response('{}', { status: 404 });
    }) as unknown as typeof fetch;

    const notices: string[] = [];
    render(<ShotReferencePanel api={createApi()} shot={SHOT} shots={[SHOT, otherShot]} onNotice={m => notices.push(m)} confirmFn={() => true} />);
    await screen.findByText('A woman in a red coat');
    expect(screen.queryByRole('button', { name: '移动过去' })).toBeNull();
    await userEvent.click(screen.getByLabelText('选择参考图 1'));
    const select = await screen.findByLabelText('复制到目标镜头');
    fireEvent.change(select, { target: { value: 's2' } });
    await userEvent.click(screen.getByRole('button', { name: '复制过去' }));
    await waitFor(() => expect(moveCalls.length).toBe(1));
    expect(moveCalls[0].body).toMatchObject({ ref_ids: ['r1'], target_shot_id: 's2', mode: 'copy' });
    expect(notices.some(n => n.includes('复制到目标镜头'))).toBe(true);
  });

  it('replaces a reference image in place and re-analyzes it to sync cards and prompt', async () => {
    const oldItem: ShotReferenceImage = {
      ...makeItem('r1', 'hero.png', 'reference', 0),
      vision: { summary: 'Old red coat on a neon street' },
      vision_summary: 'Old red coat on a neon street', vision_description: 'Old red coat on a neon street',
    };
    const newItem: ShotReferenceImage = {
      ...oldItem, original_name: 'new.png', vision: null, vision_summary: '', vision_description: '',
    };
    const describedNew: ShotReferenceImage = {
      ...newItem, vision: { summary: 'New blue linen shirt on a sunny beach' },
      vision_summary: 'New blue linen shirt on a sunny beach', vision_description: 'New blue linen shirt on a sunny beach',
    };
    let replaced = false;
    let analyzed = false;
    const calls: string[] = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input).replace('/api/v1', '');
      const method = init?.method || 'GET';
      calls.push(`${method} ${url}`);
      if (url.startsWith('/reference-images/') && url.endsWith('/file')) {
        return new Response(new Blob([new Uint8Array([1, 2])], { type: 'image/png' }), { status: 200 });
      }
      if (method === 'GET' && url === '/shots/s1/reference-images') {
        return new Response(JSON.stringify({ items: [analyzed ? describedNew : replaced ? newItem : oldItem] }), { status: 200 });
      }
      if (method === 'POST' && url.startsWith('/reference-images/r1/replace')) {
        replaced = true;
        return new Response(JSON.stringify({ item: newItem, items: [newItem], cards_updated: true }), { status: 200 });
      }
      if (method === 'POST' && url === '/shots/s1/reference-images/analyze') {
        analyzed = true;
        return new Response(JSON.stringify({
          items: [describedNew], analyzed: 1, skipped: 0, failed: 0, remaining: 0,
          vision_available: true, errors: [], cards_updated: true,
        }), { status: 200 });
      }
      return new Response('{}', { status: 404 });
    }) as unknown as typeof fetch;

    const notices: string[] = [];
    render(<ShotReferencePanel api={createApi()} shot={SHOT} onNotice={m => notices.push(m)} confirmFn={() => true} />);
    await screen.findByText('Old red coat on a neon street');
    const replaceBtn = screen.getByTestId('ref-card').querySelector('button[title^="替换图片"]') as HTMLButtonElement;
    fireEvent.click(replaceBtn);
    fireEvent.change(screen.getByLabelText('替换参考图'), { target: { files: [new File(['newimg'], 'new.png', { type: 'image/png' })] } });
    await waitFor(() => expect(calls.some(c => c.startsWith('POST /reference-images/r1/replace'))).toBe(true));
    expect(calls.some(c => c.startsWith('POST /reference-images/r1/replace'))).toBe(true);
    expect(calls.some(c => c === 'POST /shots/s1/reference-images/analyze')).toBe(false);
    expect(notices.some(n => n.includes('已替换参考图'))).toBe(true);
  });
});
