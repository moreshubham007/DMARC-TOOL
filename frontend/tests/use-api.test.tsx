import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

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
});
