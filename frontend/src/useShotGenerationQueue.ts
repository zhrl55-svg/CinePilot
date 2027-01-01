import { useCallback, useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';

export type ShotQueueEntry = {
  shotId: string;
  status: 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled';
  jobId?: string;
  error?: string;
};
type QueueSnapshot = { entries: ShotQueueEntry[]; paused: boolean };
type RemoteJob = { id: string; status: string; error_message?: string | null; error?: { message?: string } | null };

function readQueue(key: string): QueueSnapshot {
  try {
    const saved = JSON.parse(localStorage.getItem(key) || 'null') as QueueSnapshot | null;
    if (!saved?.entries) return { entries: [], paused: true };
    return { entries: saved.entries.map(item => item.status === 'running' && !item.jobId ? { ...item, status: 'pending' } : item), paused: true };
  } catch { return { entries: [], paused: true }; }
}

export function useShotGenerationQueue({ api, engine, projectId, serviceUrl, submit, onNotice }: {
  api: ApiFn;
  engine: 'tela' | 'comfyui';
  projectId: string;
  serviceUrl: string;
  submit: (shotId: string) => Promise<{ id: string }>;
  onNotice: (message: string) => void;
}) {
  const key = `cinepilot_shot_queue:${engine}:${projectId}`;
  const [queue, setQueue] = useState<QueueSnapshot>(() => readQueue(key));
  const queueRef = useRef(queue);
  const workerRef = useRef(false);
  const generationRef = useRef(0);
  const write = useCallback((next: QueueSnapshot | ((old: QueueSnapshot) => QueueSnapshot)) => {
    const value = typeof next === 'function' ? next(queueRef.current) : next;
    queueRef.current = value;
    setQueue(value);
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage unavailable */ }
  }, [key]);

  useEffect(() => {
    generationRef.current += 1;
    write(readQueue(key));
    return () => {
      generationRef.current += 1;
      write(old => ({ ...old, paused: true }));
    };
  }, [key, write]);

  const run = useCallback(async () => {
    if (workerRef.current) return;
    const generation = generationRef.current;
    workerRef.current = true;
    try {
      while (generation === generationRef.current && !queueRef.current.paused) {
        let entry = queueRef.current.entries.find(item => item.status === 'running' && item.jobId)
          || queueRef.current.entries.find(item => item.status === 'pending');
        if (!entry) break;
        if (entry.status === 'pending') {
          write(old => ({ ...old, entries: old.entries.map(item => item.shotId === entry!.shotId ? { ...item, status: 'running' } : item) }));
          try {
            const submitted = await submit(entry.shotId);
            if (generation !== generationRef.current) return;
            entry = { ...entry, status: 'running', jobId: submitted.id };
            write(old => ({ ...old, entries: old.entries.map(item => item.shotId === entry!.shotId ? entry! : item) }));
          } catch (error) {
            if (generation !== generationRef.current) return;
            const failed: ShotQueueEntry = { ...entry, status: 'failed', error: error instanceof Error ? error.message : String(error) };
            write(old => ({ ...old, entries: old.entries.map(item => item.shotId === failed.shotId ? failed : item) }));
            continue;
          }
        }
        if (!entry.jobId) continue;
        let terminal: string | null = null;
        let errorText = '';
        while (!terminal) {
          try {
            const query = engine === 'tela' ? 'tela_base_url' : 'comfyui_base_url';
            const remote = await api<RemoteJob>(`/${engine}/jobs/${entry.jobId}?${query}=${encodeURIComponent(serviceUrl)}`);
            if (['succeeded', 'failed', 'cancelled'].includes(remote.status)) {
              terminal = remote.status;
              errorText = remote.error_message || remote.error?.message || '';
            }
          } catch (error) {
            errorText = error instanceof Error ? error.message : String(error);
            if ((error as Error & { status?: number }).status === 404) terminal = 'failed';
          }
          if (generation !== generationRef.current) return;
          if (!terminal) await new Promise(resolve => window.setTimeout(resolve, 2500));
        }
        const updated: ShotQueueEntry = { ...entry, status: terminal as ShotQueueEntry['status'], error: errorText || undefined };
        write(old => ({ ...old, entries: old.entries.map(item => item.shotId === updated.shotId ? updated : item) }));
      }
      const current = queueRef.current;
      const failedCount = current.entries.filter(item => item.status === 'failed').length;
      const cancelledCount = current.entries.filter(item => item.status === 'cancelled').length;
      if (failedCount) onNotice(`队列已停下：${failedCount} 个镜头失败，可重试失败项`);
      else if (cancelledCount) onNotice(`队列已结束，${cancelledCount} 个未开始镜头已取消`);
      else if (!current.paused) onNotice('多镜头生成队列已完成');
    } finally { workerRef.current = false; }
  }, [api, engine, onNotice, serviceUrl, submit, write]);

  const start = useCallback((shotIds: string[]) => {
    if (!shotIds.length) return;
    write({ entries: shotIds.map(shotId => ({ shotId, status: 'pending' })), paused: false });
    void run();
  }, [run, write]);
  const resume = useCallback(() => {
    write(old => ({ ...old, paused: false }));
    void run();
  }, [run, write]);
  const pause = useCallback(() => write(old => ({ ...old, paused: true })), [write]);
  const cancelRemaining = useCallback(() => {
    write(old => ({ ...old, entries: old.entries.map(item => item.status === 'pending' ? { ...item, status: 'cancelled' } : item) }));
  }, [write]);
  const retryFailed = useCallback(() => {
    write(old => ({ ...old, paused: false, entries: old.entries.map(item => item.status === 'failed' ? { shotId: item.shotId, status: 'pending' } : item) }));
    void run();
  }, [run, write]);
  const clear = useCallback(() => write({ entries: [], paused: true }), [write]);
  return { queue, start, resume, pause, cancelRemaining, retryFailed, clear, working: workerRef.current };
}
