"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, withQuery } from "@/lib/api";

type Query = Parameters<typeof withQuery>[1];

export interface ApiState<T> {
  data: T | undefined;
  error: ApiError | undefined;
  loading: boolean;
  reload: () => void;
}

/**
 * Fetch `path` (GET) and re-fetch when the path or query changes. Pass `null` to skip.
 * Responses that arrive after a newer request started are ignored (no stale overwrite).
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
    api<T>(key)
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
  return {
    data: current ? state.data : undefined,
    error: current ? state.error : undefined,
    loading: key !== null && (!current || (state.data === undefined && state.error === undefined)),
    reload,
  };
}
