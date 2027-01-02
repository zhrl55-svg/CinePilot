import type { Shot } from './types';

export function shotDisplayName(shot: Shot, index: number): string {
  return shot.name?.trim() || `镜头 ${String(index + 1).padStart(3, '0')}`;
}
