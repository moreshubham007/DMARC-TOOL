import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { clearApiCache, useApi } from "@/hooks/use-api";

import { fakeApi } from "./utils";

describe("useApi cache", () => {
  it("shares one request between identical calls and shows the cached reply on the next mount", async () => {
    const server = fakeApi();
    let n = 0;
    server.on("GET", "/thing", () => ({ json: { n: ++n } }));

    const a = renderHook(() => useApi<{ n: number }>("/thing"));
    const b = renderHook(() => useApi<{ n: number }>("/thing"));
    await waitFor(() => expect(a.result.current.data).toEqual({ n: 1 }));
    expect(b.result.current.data).toEqual({ n: 1 });
    expect(server.calls.filter((c) => c.path === "/thing")).toHaveLength(1);

    // Remount: the cached reply is there at once, then replaced by a fresh one.
    a.unmount();
    const c = renderHook(() => useApi<{ n: number }>("/thing"));
    expect(c.result.current.data).toEqual({ n: 1 });
    await waitFor(() => expect(c.result.current.data).toEqual({ n: 2 }));

    // A reload never joins an older request.
    act(() => c.result.current.reload());
    await waitFor(() => expect(c.result.current.data).toEqual({ n: 3 }));

    // Clearing (sign-out, organization switch) drops cached replies.
    clearApiCache();
    const d = renderHook(() => useApi<{ n: number }>("/thing"));
    expect(d.result.current.data).toBeUndefined();
    await waitFor(() => expect(d.result.current.data).toEqual({ n: 4 }));
  });

  it("keeps what it showed when a reload can't reach the server, but not when the answer is an error", async () => {
    let server = fakeApi();
    server.on("GET", "/kept", { json: { n: 1 } });
    const { result } = renderHook(() => useApi<{ n: number }>("/kept"));
    await waitFor(() => expect(result.current.data).toEqual({ n: 1 }));

    // The server restarting (the proxy answers 502): the reply stays, marked stale...
    server.on("GET", "/kept", { status: 502, json: {} });
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.stale).toBe(true));
    expect(result.current).toMatchObject({ data: { n: 1 }, error: undefined, loading: false });

    // ...until a reload gets through.
    server.on("GET", "/kept", { json: { n: 2 } });
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.data).toEqual({ n: 2 }));
    expect(result.current.stale).toBe(false);

    // No connection at all is the same.
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.stale).toBe(true));
    expect(result.current).toMatchObject({ data: { n: 2 }, error: undefined });

    // An answer, such as "it's gone", replaces it.
    server = fakeApi();
    server.on("GET", "/kept", { status: 404, json: { detail: "Not found." } });
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.error?.status).toBe(404));
    expect(result.current).toMatchObject({ data: undefined, stale: false });
  });
});
