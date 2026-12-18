import { useCallback, useEffect, useRef, useState } from "react";
import { api, wsUrl } from "./api";
import { IS_LOCAL } from "./backend";

export interface LiveEvent {
  type: string;
  project_id: string | null;
  at: string;
  data: Record<string, unknown>;
}

/** Fetch a JSON resource with manual refresh. */
export function useResource<T>(url: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const urlRef = useRef(url);
  urlRef.current = url;

  const refresh = useCallback(async () => {
    if (!urlRef.current) return;
    try {
      const d = await api.get<T>(urlRef.current);
      setData(d);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    refresh();
  }, [url, refresh]);

  return { data, error, loading, refresh, setData };
}

/** Subscribe to live server events (WebSocket) for a project, or all projects with "*". */
export function useLiveEvents(channel: string | null, onEvent: (e: LiveEvent) => void) {
  const handler = useRef(onEvent);
  handler.current = onEvent;
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!channel) return;
    let ws: WebSocket | null = null;
    let closed = false;
    let retry: number | undefined;
    let failures = 0; // a website without a backend must not retry every 1.5 s forever
    const connect = () => {
      const path = channel === "*" ? "/ws" : `/ws/projects/${channel}`;
      ws = new WebSocket(wsUrl(path));
      ws.onopen = () => {
        failures = 0;
        setConnected(true);
      };
      ws.onmessage = (m) => {
        try {
          const e = JSON.parse(m.data) as LiveEvent;
          if (e.type !== "hello") handler.current(e);
        } catch {
          /* ignore */
        }
      };
      ws.onclose = () => {
        setConnected(false);
        if (!closed) retry = window.setTimeout(connect, IS_LOCAL ? 1500 : Math.min(60000, 1500 * 2 ** failures++));
      };
    };
    connect();
    return () => {
      closed = true;
      window.clearTimeout(retry);
      ws?.close();
    };
  }, [channel]);
  return connected;
}

/** Overlay the latest real progress event onto a task fetched from the API. */
export function withLiveProgress<T extends { id: string; status: string; progress: { current: number | null; total: number | null; label: string | null } }>(
  task: T | null,
  e: LiveEvent | null,
): T | null {
  if (!task || !e || e.type !== "task.progress" || e.data.task_id !== task.id) return task;
  if (task.status !== "running" && task.status !== "pending") return task;
  const d = e.data as { current: number | null; total: number | null; label: string | null };
  return { ...task, status: "running", progress: { current: d.current, total: d.total, label: d.label } };
}

/** Debounced refresh helper: collapse bursts of events into one fetch. */
export function useDebounced(fn: () => void, ms = 300) {
  const t = useRef<number>();
  const f = useRef(fn);
  f.current = fn;
  return useCallback(() => {
    window.clearTimeout(t.current);
    t.current = window.setTimeout(() => f.current(), ms);
  }, [ms]);
}

/** Ticks every second (for live timers). */
export function useNow(active = true) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [active]);
  return now;
}
