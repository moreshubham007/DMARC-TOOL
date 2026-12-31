/**
 * Test helpers: a fake API server (fetch mock with per-route handlers) and control over
 * the mocked next/navigation (see setup.ts).
 */
import { render } from "@testing-library/react";
import { vi } from "vitest";

import { AuthProvider } from "@/components/auth-provider";
import { Toaster } from "@/components/ui/sonner";
import type { Me, Role } from "@/lib/types";

import { navigation } from "./navigation";

export { navigation };

type Handler = (body: unknown, url: URL) => { status?: number; json?: unknown };
export interface FakeApi {
  calls: { method: string; path: string; query: URLSearchParams; body: unknown }[];
  on: (method: string, path: string, handler: Handler | { status?: number; json?: unknown }) => void;
}

export function fakeApi(): FakeApi {
  const routes = new Map<string, Handler>();
  const api: FakeApi = {
    calls: [],
    on(method, path, handler) {
      routes.set(`${method} ${path}`, typeof handler === "function" ? handler : () => handler);
    },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = new URL(input, "http://localhost");
      const method = init?.method ?? "GET";
      const path = url.pathname.replace(/^\/api\/v1/, "");
      // A form (mail with files) is seen as its JSON `payload` and the names of its `files`.
      const body =
        init?.body instanceof FormData
          ? {
              payload: JSON.parse(String(init.body.get("payload"))),
              files: init.body.getAll("files").map((f) => (f as File).name),
            }
          : init?.body
            ? JSON.parse(String(init.body))
            : undefined;
      api.calls.push({ method, path, query: url.searchParams, body });
      const handler = routes.get(`${method} ${path}`);
      const result = handler ? handler(body, url) : { status: 404, json: { detail: "Not found." } };
      const status = result.status ?? 200;
      // `json: null` is sent as null, as FastAPI sends a None.
      return new Response(status === 204 ? null : JSON.stringify(result.json === undefined ? {} : result.json), {
        status,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return api;
}

export function me(role: Role = "owner", overrides: Partial<Me["user"]> = {}): Me {
  return {
    user: {
      email: "owner@acme.example",
      full_name: "Olivia Owner",
      email_verified: true,
      is_platform_admin: false,
      time_zone: null,
      ...overrides,
    },
    organizations: [
      { slug: "acme", name: "Acme", role, status: "active" },
      { slug: "beta", name: "Beta", role: "viewer", status: "active" },
    ],
    current_organization: "acme",
    csrf_token: "csrf-from-login",
    unacknowledged_updates: 0,
    inbox_unread: 0,
  };
}

export function renderWithAuth(ui: React.ReactElement) {
  // <Toaster/> so tests can assert on toast.error/success messages, same as production.
  return render(
    <AuthProvider>
      {ui}
      <Toaster />
    </AuthProvider>,
  );
}

export function resetNavigation(path = "/dashboard", search = "", params: Record<string, string> = {}) {
  navigation.push.mockReset();
  navigation.replace.mockReset();
  navigation.pathname = path;
  navigation.search = new URLSearchParams(search);
  navigation.params = params;
}
