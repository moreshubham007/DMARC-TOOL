import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { toast } from "sonner";
import { afterEach, vi } from "vitest";

import { clearApiCache } from "@/hooks/use-api";

afterEach(() => {
  cleanup();
  clearApiCache(); // each test serves its own fake API
  toast.dismiss(); // sonner shows the next test's <Toaster/> any toast still open
});

// jsdom lacks a few browser APIs that Radix UI and Recharts use.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;
Element.prototype.scrollIntoView ??= vi.fn();
// ProseMirror (the inbox's mail editor) measures text to keep the cursor in view.
const noRect = { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, toJSON: () => ({}) };
Range.prototype.getClientRects ??= () => Object.assign([], { item: () => null }) as unknown as DOMRectList;
Range.prototype.getBoundingClientRect ??= () => noRect as DOMRect;
document.elementFromPoint ??= () => null;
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
