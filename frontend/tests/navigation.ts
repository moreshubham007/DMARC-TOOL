import { vi } from "vitest";

/** Mutable state behind the mocked next/navigation (see setup.ts). */
export const navigation = {
  push: vi.fn(),
  replace: vi.fn(),
  search: new URLSearchParams(),
  pathname: "/dashboard",
  params: {} as Record<string, string>,
};
