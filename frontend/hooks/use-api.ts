"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, withQuery } from "@/lib/api";

type Query = Parameters<typeof withQuery>[1];

// Last response per URL, shown at once on the next visit while a fresh copy loads, and
// requests in flight, so identical GETs started together share one network call.
const cache = new Map<string, unknown>();
const inFlight = new Map<string, Promise<unknown>>();
let generation = 0; // bumped on clear, so a reply to an older request is never cached

/** Forget every cached response. Called whenever the signed-in user or organization changes. */
export function clearApiCache(): void {
  generation++;
  cache.clear();
  inFlight.clear();
}

/** `fresh`: never join a request started earlier (a reload after a change must see it). */
function load<T>(key: string, fresh: boolean): Promise<T> {
  let request = fresh ? undefined : (inFlight.get(key) as Promise<T> | undefined);
  if (!request) {
    const started = generation;
    request = api<T>(key).then((data) => {
      if (started === generation) {
        cache.set(key, data);
        inFlight.delete(key);
      }
      return data;
    });
    request.catch(() => {
      if (started === generation) inFlight.delete(key);
    });
    inFlight.set(key, request);
  }
  return request;
}

export interface ApiState<T> {
  data: T | undefined;
  error: ApiError | undefined;
  loading: boolean;
  reload: () => void;
}

/**
 * Fetch `path` (GET) and re-fetch when the path or query changes. Pass `null` to skip.
 * Responses that arrive after a newer request started are ignored (no stale overwrite).
 * A cached response for the same URL is returned immediately and replaced when the new one
 * arrives (stale-while-revalidate).
 */
export function useApi<T>(path: string | null, query?: Query): ApiState<T> {
  const key = path === null ? null : withQuery(path, query);
  const [state, setState] = useState<{ key: string | null; data?: T; error?: ApiError }>({
    key: null,
  });
  const [version, setVersion] = useState(0);
  const latest = useRef(0);

  useEffect(() => {
    if (key === null) return;
    const request = ++latest.current;
    load<T>(key, version > 0)
      .then((data) => {
        if (request === latest.current) setState({ key, data });
      })
      .catch((error: unknown) => {
        if (request !== latest.current) return;
        const apiError = error instanceof ApiError ? error : new ApiError(0, "Request failed.");
        setState({ key, error: apiError });
      });
  }, [key, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const current = state.key === key;
  const cached = key === null || current ? undefined : (cache.get(key) as T | undefined);
  return {
    data: current ? state.data : cached,
    error: current ? state.error : undefined,
    loading: key !== null && (!current || (state.data === undefined && state.error === undefined)),
    reload,
  };
}

/** Reload `reload` every `ms` while `active`. */
export function usePolling(active: boolean, reload: () => void, ms: number) {
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(reload, ms);
    return () => window.clearInterval(id);
  }, [active, reload, ms]);
}
