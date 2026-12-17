import { useCallback, useEffect, useRef, useState } from 'react';

export const BASE = import.meta.env.VITE_API_URL ?? 'http://localhost:8000/api';

export async function api(path, { method = 'GET', body } = {}) {
  let response;
  try {
    response = await fetch(BASE + path, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error('Cannot reach the API. Is uvicorn running?');
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(
      Array.isArray(detail)
        ? detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join('; ')
        : detail ?? `Request failed (${response.status})`,
    );
  }
  return data;
}

/** GET a path, optionally again every `every` ms. Late replies to old paths are ignored. */
export function useApi(path, every) {
  const [state, setState] = useState({ path: null, data: null, error: null });
  const latest = useRef(0);

  const reload = useCallback(async () => {
    if (!path) return;
    const ticket = ++latest.current;
    try {
      const data = await api(path);
      if (ticket === latest.current) setState({ path, data, error: null });
    } catch (error) {
      if (ticket === latest.current) {
        setState((s) => ({ path, data: s.path === path ? s.data : null, error: error.message }));
      }
    }
  }, [path]);

  useEffect(() => {
    reload();
    if (!every) return undefined;
    const timer = setInterval(reload, every);
    return () => clearInterval(timer);
  }, [reload, every]);

  const current = state.path === path;
  return { data: current ? state.data : null, error: current ? state.error : null, reload };
}
