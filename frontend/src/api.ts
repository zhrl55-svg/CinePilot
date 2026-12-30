export function createApi(basePath = '/api/v1', getAuthToken?: () => string) {
  return async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
    const token = getAuthToken?.();
    const headers: Record<string, string> = { ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }) };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    Object.assign(headers, options.headers as Record<string, string> || {});
    const res = await fetch(basePath + path, { ...options, headers });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const body = await res.json();
        if (body?.error) msg = `${body.error.message}（${body.error.code}${body.error.request_id ? ' · ' + String(body.error.request_id).slice(0, 8) : ''}）`;
        else msg += ' ' + JSON.stringify(body).slice(0, 200);
      } catch { /* keep HTTP status */ }
      const err = new Error(msg) as Error & { status?: number };
      err.status = res.status;
      throw err;
    }
    if (res.status === 204) return undefined as T;
    return res.json() as Promise<T>;
  };
}

export type ApiFn = ReturnType<typeof createApi>;
