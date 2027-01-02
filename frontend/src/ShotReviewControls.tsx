import React, { useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import type { Shot } from './types';

type ReviewField = 'review_status' | 'review_note';

export function ShotReviewControls({ shot, api, onSaved, onError }: {
  shot: Shot; api: ApiFn; onSaved: (shot: Shot) => void; onError: (error: unknown) => void;
}) {
  const latest = useRef(shot);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const [status, setStatus] = useState(shot.review_status || 'pending');
  const [note, setNote] = useState(shot.review_note || '');
  const noteFocused = useRef(false);
  const pending = useRef(0);

  useEffect(() => {
    if (shot.version < latest.current.version) return;
    latest.current = shot;
    if (!pending.current) setStatus(shot.review_status || 'pending');
    if (!noteFocused.current && !pending.current) setNote(shot.review_note || '');
  }, [shot]);

  const save = (field: ReviewField, value: string) => {
    pending.current += 1;
    queue.current = queue.current.then(async () => {
      const base = latest.current;
      try {
        let updated: Shot;
        try {
          updated = await api<Shot>(`/shots/${base.id}`, { method: 'PATCH', body: JSON.stringify({ expected_version: base.version, changes: { [field]: value } }) });
        } catch (error) {
          if ((error as { status?: number })?.status !== 409) throw error;
          const rows = await api<Shot[]>(`/projects/${base.project_id}/shots`);
          const fresh = rows.find(row => row.id === base.id);
          if (!fresh) throw error;
          latest.current = fresh;
          onSaved(fresh);
          if ((fresh[field] || '') !== (base[field] || '') && (fresh[field] || '') !== value) throw error;
          updated = (fresh[field] || '') === value ? fresh : await api<Shot>(`/shots/${base.id}`, {
            method: 'PATCH', body: JSON.stringify({ expected_version: fresh.version, changes: { [field]: value } }),
          });
        }
        latest.current = updated;
        onSaved(updated);
      } catch (error) {
        onError(error);
      } finally {
        pending.current -= 1;
        if (!pending.current) {
          setStatus(latest.current.review_status || 'pending');
          if (!noteFocused.current) setNote(latest.current.review_note || '');
        }
      }
    });
  };

  return <div className="row">
    <select aria-label="审片状态" value={status} onChange={e => {
      const value = e.target.value as Shot['review_status'];
      setStatus(value);
      save('review_status', value);
    }}><option value="pending">待审</option><option value="approved">已通过</option><option value="revision">需修改</option></select>
    <input aria-label="审片备注" value={note} placeholder="审片备注" style={{ flex: 1 }}
      onFocus={() => { noteFocused.current = true; }} onChange={e => setNote(e.target.value)}
      onBlur={e => {
        noteFocused.current = false;
        if (e.target.value !== (latest.current.review_note || '')) save('review_note', e.target.value);
      }} />
  </div>;
}
