import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { MvRenderPanel } from './MvRenderPanel';
import type { ApiFn } from './api';
import type { Project } from './types';

const project: Project = { id: 'p1', name: '测试', project_type: 'music_video', aspect_ratio: '16:9', target_duration_ms: 5000, language: 'zh-CN', status: 'draft', revision: 1 };

describe('导出中心剪辑位预览', () => {
  it('显示采用的视频，切换版本时更新预览并隐藏已有视频的描述', async () => {
    const first = { job_id: 'j1', filename: 'one.mp4', source: 'tela', path: 'one.mp4', created_at: 2, download_url: '/video/one' };
    const second = { job_id: 'j2', filename: 'two.mp4', source: 'comfyui', path: 'two.mp4', created_at: 1, download_url: '/video/two' };
    const api = vi.fn().mockResolvedValue({ shot_count: 1, ready_count: 1, missing_shot_labels: [], total_duration_ms: 5000,
      items: [{ index: 0, shot_id: 's1', caption: '不应显示的镜头描述', duration_ms: 5000, start_ms: 0, video: first, video_versions: [first, second] }] });
    render(<MvRenderPanel api={api as unknown as ApiFn} project={project} shots={[]} onNotice={vi.fn()} />);
    const video = await screen.findByLabelText('S001 视频预览');
    expect(video).toHaveAttribute('src', '/video/one');
    expect(screen.queryByText('不应显示的镜头描述')).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText('S1成片版本'), 'j2::two.mp4');
    expect(screen.getByLabelText('S001 视频预览')).toHaveAttribute('src', '/video/two');
  });
});
