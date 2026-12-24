"use client";

import { Fragment } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

export type InboxAction =
  | "next"
  | "previous"
  | "first"
  | "last"
  | "open"
  | "close"
  | "read"
  | "unread"
  | "flag"
  | "delete"
  | "deleteForever"
  | "move"
  | "selectAll"
  | "reply"
  | "replyAll"
  | "forward"
  | "new"
  | "search"
  | "sync"
  | "help";

/** Outlook's keys, where the browser lets a page have them. */
export const SHORTCUTS: [keys: string, action: InboxAction, label: string][] = [
  ["↓ or Ctrl+.", "next", "Next message"],
  ["↑ or Ctrl+,", "previous", "Previous message"],
  ["Home", "first", "First message"],
  ["End", "last", "Last message"],
  ["Enter", "open", "Open the message, with the reading pane off"],
  ["Esc", "close", "Close the message"],
  ["Ctrl+Q", "read", "Mark as read"],
  ["Ctrl+U", "unread", "Mark as unread"],
  ["Insert", "flag", "Flag or unflag"],
  ["Delete", "delete", "Delete"],
  ["Shift+Delete", "deleteForever", "Delete forever"],
  ["Ctrl+Shift+V", "move", "Move to a folder"],
  ["Ctrl+A", "selectAll", "Select every message shown"],
  ["Ctrl+R", "reply", "Reply"],
  ["Ctrl+Shift+R", "replyAll", "Reply all"],
  ["Ctrl+Shift+F", "forward", "Forward"],
  ["N", "new", "New email"],
  ["Ctrl+E or /", "search", "Search mail"],
  ["F9", "sync", "Check for new mail"],
  ["?", "help", "Show these shortcuts"],
];

const KEYS = new Map<string, InboxAction>([
  ["ArrowDown", "next"],
  ["ArrowUp", "previous"],
  ["Home", "first"],
  ["End", "last"],
  ["Enter", "open"],
  ["Escape", "close"],
  ["Insert", "flag"],
  ["Delete", "delete"],
  ["Backspace", "delete"],
  ["/", "search"],
  ["F9", "sync"],
  ["?", "help"],
  ["n", "new"],
]);
const CTRL_KEYS = new Map<string, InboxAction>([
  [".", "next"],
  [",", "previous"],
  ["q", "read"],
  ["u", "unread"],
  ["r", "reply"],
  ["e", "search"],
  ["v", "move"],
  ["a", "selectAll"],
  ["f", "forward"],
]);
const MOVES = new Set<InboxAction>(["next", "previous", "first", "last", "open", "selectAll"]);

/**
 * The inbox action a key press asks for, or null. Keys typed into a field, or pressed in a
 * dialog or menu, are theirs; arrows and Enter in the reading pane or on a button are too.
 */
export function shortcutFor(event: KeyboardEvent): InboxAction | null {
  if (event.defaultPrevented || event.altKey) return null;
  const mod = event.ctrlKey || event.metaKey;
  let action = mod ? CTRL_KEYS.get(event.key.toLowerCase()) : KEYS.get(event.key);
  if (action === "reply" && event.shiftKey) action = "replyAll";
  if (action === "delete" && event.shiftKey) action = "deleteForever";
  if ((action === "move" || action === "forward") && !event.shiftKey) return null; // Ctrl+V pastes, Ctrl+F finds
  if (!action || (action === "delete" && event.repeat)) return null; // a held key deletes one message
  const target = event.target instanceof Element ? event.target : null;
  if (
    target?.closest(
      "input:not([type=checkbox]), textarea, select, [contenteditable=''], [contenteditable=true], [role=dialog], [role=menu], [role=listbox], [role=combobox]",
    )
  ) {
    return null;
  }
  if (MOVES.has(action) && target?.closest("article, a, button:not([data-row]), [role=separator]")) return null;
  return action;
}

export function ShortcutsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Keyboard shortcuts</DialogTitle>
          <DialogDescription>They work while you aren&apos;t typing. On a Mac, use ⌘ for Ctrl.</DialogDescription>
        </DialogHeader>
        <dl className="grid grid-cols-[auto_1fr] items-center gap-x-6 gap-y-2 text-sm">
          {SHORTCUTS.map(([keys, action, label]) => (
            <Fragment key={action}>
              <dt>
                <kbd className="rounded border bg-muted px-1.5 py-0.5 font-mono text-xs">{keys}</kbd>
              </dt>
              <dd>{label}</dd>
            </Fragment>
          ))}
        </dl>
      </DialogContent>
    </Dialog>
  );
}
