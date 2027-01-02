import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { VideoJobTiming } from './VideoJobTiming';

describe('视频生成时间', () => {
  it('显示本地提交时间和实际记录的生成耗时', () => {
    const created = '2027-01-02T03:04:00+00:00';
    render(<VideoJobTiming job={{ status: 'succeeded', created_at: created,
      started_at: '2027-01-02T03:05:00+00:00', finished_at: '2027-01-02T03:07:05+00:00' }} />);
    expect(screen.getByText(/提交时间（本地）/).textContent).toContain(new Date(created).toLocaleString('zh-CN', { hour12: false }));
    expect(screen.getByText(/生成用时/).textContent).toContain('2 分 5 秒');
  });

  it('缺少开始时间时不推算耗时', () => {
    render(<VideoJobTiming job={{ status: 'succeeded', created_at: '2027-01-02T03:04:00+00:00' }} />);
    expect(screen.getByText(/生成用时/).textContent).toContain('暂无记录');
  });
});
