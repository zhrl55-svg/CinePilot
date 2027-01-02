import React, { useId } from 'react';
import type { Shot } from './types';
import { shotDisplayName } from './shotDisplayName';

export function BatchShotSelector({ shots, ids, setIds }: {
  shots: Shot[]; ids: string[]; setIds: React.Dispatch<React.SetStateAction<string[]>>;
}) {
  const prefix = useId();
  const byId = new Map(shots.map((shot, index) => [shot.id, { shot, index }]));
  const selected = ids.flatMap(id => { const item = byId.get(id); return item ? [item] : []; });
  let selectedSlot = 0;
  // 保持未选镜头的位置，让已选镜头按队列顺序显示在其原有位置中。
  const displayed = shots.map((shot, index) => ids.includes(shot.id) ? selected[selectedSlot++] : { shot, index });
  const move = (id: string, delta: number) => setIds(current => {
    const from = current.indexOf(id), to = from + delta;
    if (from < 0 || to < 0 || to >= current.length) return current;
    const next = [...current];
    [next[from], next[to]] = [next[to], next[from]];
    return next;
  });
  const toggle = (id: string, checked: boolean) => setIds(current => checked
    ? current.includes(id) ? current : [...current, id]
    : current.filter(item => item !== id));
  const label = (index: number) => `S${String(index + 1).padStart(3, '0')}`;

  return <div className="batchShotSelector">
    <strong>选择镜头</strong>
    <div className="batchShotGrid" style={{ gridTemplateRows: `repeat(${Math.max(1, Math.ceil(shots.length / 2))}, auto)` }}>
      {displayed.map(({ shot, index }) => {
        const order = ids.indexOf(shot.id);
        const inputId = `${prefix}-${shot.id}`;
        return <div className="batchShotOption" key={shot.id}>
          <input id={inputId} type="checkbox" checked={order >= 0} onChange={e => toggle(shot.id, e.target.checked)} />
          <div className="batchShotText">
            <label htmlFor={inputId}>{label(index)} · {shotDisplayName(shot, index)}</label>
            {order >= 0 && <span className="batchShotActions">
              <button type="button" title="上移" aria-label={`${label(index)} 上移`} disabled={order === 0} onClick={() => move(shot.id, -1)}>↑</button>
              <button type="button" title="下移" aria-label={`${label(index)} 下移`} disabled={order === ids.length - 1} onClick={() => move(shot.id, 1)}>↓</button>
            </span>}
          </div>
        </div>;
      })}
    </div>
  </div>;
}
