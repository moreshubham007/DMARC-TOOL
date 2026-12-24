"use client";

import { useCallback, useEffect, useState } from "react";

export type ReadingPanePosition = "right" | "bottom" | "off";
export type Density = "comfortable" | "compact";

/** How the inbox is laid out, kept in this browser. */
export interface InboxLayout {
  pane: ReadingPanePosition;
  density: Density;
  folderWidth: number; // pixels
  listWidth: number; // with the reading pane on the right
  listHeight: number; // with the reading pane at the bottom
  railed: boolean; // folder pane narrowed to icons
  closed: string[]; // mailboxes whose folders are hidden
  conversations: boolean; // each conversation as one row
}

const KEY = "inbox-layout";
const DEFAULT_LAYOUT: InboxLayout = {
  pane: "right",
  density: "comfortable",
  folderWidth: 224,
  listWidth: 380,
  listHeight: 320,
  railed: false,
  closed: [],
  conversations: false,
};

function stored(): InboxLayout {
  try {
    const layout = { ...DEFAULT_LAYOUT, ...JSON.parse(localStorage.getItem(KEY) ?? "{}") } as InboxLayout;
    const valid =
      ["right", "bottom", "off"].includes(layout.pane) &&
      ["comfortable", "compact"].includes(layout.density) &&
      [layout.folderWidth, layout.listWidth, layout.listHeight].every(Number.isFinite) &&
      typeof layout.railed === "boolean" &&
      typeof layout.conversations === "boolean" &&
      Array.isArray(layout.closed);
    return valid ? layout : DEFAULT_LAYOUT; // an edited or outdated value starts over
  } catch {
    return DEFAULT_LAYOUT;
  }
}

export function useInboxLayout() {
  // The inbox renders only in the browser, after sign-in, so localStorage is there.
  const [layout, setLayout] = useState(() => (typeof window === "undefined" ? DEFAULT_LAYOUT : stored()));
  useEffect(() => localStorage.setItem(KEY, JSON.stringify(layout)), [layout]);
  const change = useCallback((changes: Partial<InboxLayout>) => setLayout((l) => ({ ...l, ...changes })), []);
  return [layout, change] as const;
}
