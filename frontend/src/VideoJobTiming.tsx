import React, { useEffect, useState } from 'react';

type JobTiming = {
  created_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  status: string;
};

function localTime(value?: string | null): string {
  if (!value) return '未知';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '未知' : date.toLocaleString('zh-CN', { hour12: false });
}

function elapsedText(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  return (hours ? `${hours} 小时 ` : '') + (minutes ? `${minutes} 分 ` : '') + `${total % 60} 秒`;
}

export function VideoJobTiming({ job }: { job: JobTiming }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (job.status !== 'running' || !job.started_at || job.finished_at) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [job.status, job.started_at, job.finished_at]);
  const start = job.started_at ? Date.parse(job.started_at) : NaN;
  const end = job.finished_at ? Date.parse(job.finished_at) : job.status === 'running' ? now : NaN;
  const duration = Number.isFinite(start) && Number.isFinite(end) && end >= start
    ? elapsedText((end - start) / 1000) + (job.finished_at ? '' : '（计时中）')
    : job.status === 'queued' ? '等待开始' : '暂无记录';
  return <span>提交时间（本地） {localTime(job.created_at)} · 生成用时 {duration}</span>;
}
