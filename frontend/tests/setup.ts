import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { clearApiCache } from "@/hooks/use-api";

afterEach(() => {
  cleanup();
  clearApiCache(); // each test serves its own fake API
});

// jsdom lacks a few browser APIs that Radix UI and Recharts use.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;
Element.prototype.scrollIntoView ??= vi.fn();
Element.prototype.hasPointerCapture ??= () => false;
Element.prototype.releasePointerCapture ??= vi.fn();
window.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addEventListener: vi.fn(),
  removeEventListener: vi.fn(),
  addListener: vi.fn(),
  removeListener: vi.fn(),
  dispatchEvent: () => false,
})) as typeof window.matchMedia;

vi.mock("next/navigation", async () => {
  const { navigation } = await import("./navigation");
  return {
    useRouter: () => ({
      push: navigation.push,
      replace: navigation.replace,
      back: vi.fn(),
      refresh: vi.fn(),
    }),
    useSearchParams: () => navigation.search,
    usePathname: () => navigation.pathname,
    useParams: () => navigation.params,
  };
});
