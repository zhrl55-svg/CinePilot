import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ShotVideoVersions, videoKey } from './ShotVideoVersions';
import type { ShotVideo } from './ShotVideoVersions';

const newest: ShotVideo = { source: 'comfyui', job_id: 'new', filename: 'new.mp4', download_url: '/new', created_at: 2 };
const older: ShotVideo = { source: 'tela', job_id: 'old', filename: 'old.mp4', download_url: '/old', created_at: 1 };

describe('分镜视频版本', () => {
  it('切换预览后可以采用旧版本', async () => {
    const onPreview = vi.fn();
    const onAdopt = vi.fn();
    const media = { shot_id: 's1', status: 'ready' as const, video: newest, video_versions: [newest, older] };
    const { rerender } = render(<ShotVideoVersions media={media} previewKey="" onPreview={onPreview} onAdopt={onAdopt} busy={false} />);
    await userEvent.click(screen.getByRole('button', { name: '下一版' }));
    expect(onPreview).toHaveBeenCalledWith(videoKey(older));
    rerender(<ShotVideoVersions media={media} previewKey={videoKey(older)} onPreview={onPreview} onAdopt={onAdopt} busy={false} />);
    await userEvent.click(screen.getByRole('button', { name: '设为采用版本' }));
    expect(onAdopt).toHaveBeenCalledWith(older);
  });

  it('标记采用版本并支持恢复自动选择', async () => {
    const onAdopt = vi.fn();
    render(<ShotVideoVersions media={{ shot_id: 's1', status: 'ready', video: older, video_versions: [newest, older], has_adopted_video: true }}
      previewKey="" onPreview={vi.fn()} onAdopt={onAdopt} busy={false} />);
    expect(screen.getByRole('button', { name: '设为采用版本' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: '恢复自动采用最新' }));
    expect(onAdopt).toHaveBeenCalledWith(null);
  });
});
