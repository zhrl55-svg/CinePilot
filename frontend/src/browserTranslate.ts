/**
 * 浏览器内置本地翻译（Chrome / Edge 内置 Translator API）。
 * 无需接入大语言模型、无需 API Key，模型下载到本机后完全离线运行。
 */

export type TranslateDirection = 'en2cn' | 'cn2en';
export type BrowserAvailability = 'available' | 'downloadable' | 'downloading' | 'unavailable' | 'unsupported';

interface BrowserTranslatorInstance {
  translate(input: string): Promise<string>;
  destroy?: () => void;
}

interface BrowserTranslatorFactory {
  availability(options: { sourceLanguage: string; targetLanguage: string }): Promise<string>;
  create(options: {
    sourceLanguage: string;
    targetLanguage: string;
    monitor?: (m: EventTarget) => void;
  }): Promise<BrowserTranslatorInstance>;
}

function getFactory(): BrowserTranslatorFactory | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as { Translator?: BrowserTranslatorFactory };
  return w.Translator ?? null;
}

export function hasBrowserTranslator(): boolean {
  return getFactory() !== null;
}

export async function browserTranslateAvailability(direction: TranslateDirection): Promise<BrowserAvailability> {
  const factory = getFactory();
  if (!factory) return 'unsupported';
  const pair = direction === 'cn2en'
    ? { sourceLanguage: 'zh', targetLanguage: 'en' }
    : { sourceLanguage: 'en', targetLanguage: 'zh' };
  try {
    const state = await factory.availability(pair);
    if (state === 'available' || state === 'downloadable' || state === 'downloading' || state === 'unavailable') {
      return state;
    }
    return 'unavailable';
  } catch {
    return 'unavailable';
  }
}

// Reuse translator instances per language pair to avoid repeated model loads.
const cache = new Map<string, Promise<BrowserTranslatorInstance>>();
const loadingListeners = new Map<string, Set<(pct: number) => void>>();

function getTranslator(direction: TranslateDirection, onProgress?: (pct: number) => void): Promise<BrowserTranslatorInstance> {
  const factory = getFactory();
  if (!factory) return Promise.reject(new Error('当前浏览器不支持内置翻译 API'));
  const pair = direction === 'cn2en'
    ? { sourceLanguage: 'zh', targetLanguage: 'en' }
    : { sourceLanguage: 'en', targetLanguage: 'zh' };
  const key = `${pair.sourceLanguage}-${pair.targetLanguage}`;
  if (onProgress) {
    if (!loadingListeners.has(key)) loadingListeners.set(key, new Set());
    loadingListeners.get(key)!.add(onProgress);
  }
  if (!cache.has(key)) {
    const p = factory.create({
      ...pair,
      monitor(m: EventTarget) {
        m.addEventListener('downloadprogress', ev => {
          const loaded = (ev as ProgressEvent).loaded ?? 0;
          const pct = Math.round(loaded * 100);
          loadingListeners.get(key)?.forEach(fn => fn(pct));
        });
      },
    }).catch(err => {
      cache.delete(key);
      throw err;
    });
    cache.set(key, p);
  }
  return cache.get(key)!;
}

/** Clear cached translator (e.g. after a failed download) so a retry can start cleanly. */
export function resetBrowserTranslator(direction: TranslateDirection): void {
  const prefix = direction === 'cn2en' ? 'zh-en' : 'en-zh';
  const p = cache.get(prefix);
  cache.delete(prefix);
  if (p) {
    void p.then(inst => inst.destroy?.()).catch(() => undefined);
  }
}

/**
 * Translate text locally in the browser. Returns null if browser translation is unsupported
 * or language pack download fails (so caller can fall back gracefully).
 */
export async function translateWithBrowser(
  text: string,
  direction: TranslateDirection,
  opts: { onProgress?: (pct: number) => void; timeoutMs?: number } = {},
): Promise<string | null> {
  const clean = (text || '').trim();
  if (!clean) return '';
  const avail = await browserTranslateAvailability(direction);
  if (avail === 'unsupported' || avail === 'unavailable') return null;

  const timeoutMs = opts.timeoutMs ?? (avail === 'available' ? 45000 : 300000);
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const inst = await Promise.race([
      getTranslator(direction, opts.onProgress),
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error('浏览器翻译语言包准备超时')), timeoutMs);
      }),
    ]);
    const translated = await inst.translate(clean);
    return translated?.trim() || null;
  } catch {
    // If creation failed (e.g. user activation required for download), drop broken cache entry
    // only when it is not yet resolved; resolved instance may still work for next call.
    return null;
  } finally {
    if (timer) clearTimeout(timer);
  }
}
