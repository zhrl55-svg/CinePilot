import type { ApiFn } from './api';
import type { AssetImage } from './types';

// Adopt previously imported local images that predate automatic injection.
export async function loadAssetImages(api: ApiFn, type: AssetImage['asset_type'], id: string): Promise<AssetImage[]> {
  const path = `/assets/${type}/${id}/images`;
  const { items } = await api<{ items: AssetImage[] }>(path);
  const pending = items.filter(image => image.source === 'local' && !image.is_confirmed);
  if (!pending.length) return items;
  for (const image of pending) await api(`/asset-images/${image.id}/confirm`, { method: 'POST' });
  return (await api<{ items: AssetImage[] }>(path)).items;
}
