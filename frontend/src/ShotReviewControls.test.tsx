import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ShotReviewControls } from './ShotReviewControls';
import type { ApiFn } from './api';
import type { Shot } from './types';

const shot: Shot = {
  id: 's1', project_id: 'p1', scene_id: null, character_ids: [], order_index: 0, start_ms: 0, duration_ms: 5000,
  shot_size: 'medium', camera_angle: 'eye_level', camera_motion: 'static', action: '测试', narrative_purpose: '',
  director_notes: '', review_status: 'pending', review_note: '', version: 1,
};

describe('镜头审片', () => {
  it('备注保存与下拉选择按版本顺序提交', async () => {
    let release!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    const bodies: { expected_version: number; changes: Partial<Shot> }[] = [];
    const api = vi.fn(async (_path: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      bodies.push(body);
      if (bodies.length === 1) await gate;
      return { ...shot, review_note: '备注', ...body.changes, version: body.expected_version + 1 };
    });
    const onSaved = vi.fn();
    render(<ShotReviewControls shot={shot} api={api as unknown as ApiFn} onSaved={onSaved} onError={vi.fn()} />);
    await userEvent.type(screen.getByLabelText('审片备注'), '备注');
    await userEvent.selectOptions(screen.getByLabelText('审片状态'), 'approved');
    expect(screen.getByLabelText('审片状态')).toHaveValue('approved');
    release();
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(2));
    expect(bodies).toEqual([
      { expected_version: 1, changes: { review_note: '备注' } },
      { expected_version: 2, changes: { review_status: 'approved' } },
    ]);
  });

  it('版本冲突时刷新并重试未被修改的审片状态', async () => {
    const fresh = { ...shot, action: '已更新', version: 4 };
    const api = vi.fn().mockRejectedValueOnce(Object.assign(new Error('版本冲突'), { status: 409 }))
      .mockResolvedValueOnce([fresh]).mockResolvedValueOnce({ ...fresh, review_status: 'revision', version: 5 });
    const onSaved = vi.fn();
    const onError = vi.fn();
    render(<ShotReviewControls shot={shot} api={api as unknown as ApiFn} onSaved={onSaved} onError={onError} />);
    await userEvent.selectOptions(screen.getByLabelText('审片状态'), 'revision');
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(2));
    expect(JSON.parse(api.mock.calls[2][1].body)).toEqual({ expected_version: 4, changes: { review_status: 'revision' } });
    expect(onError).not.toHaveBeenCalled();
    expect(screen.getByLabelText('审片状态')).toHaveValue('revision');
  });
});
