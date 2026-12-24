"use client";

import { Archive, Flag, FolderInput, type LucideIcon, Mail, MailOpen, OctagonAlert, ShieldCheck, Trash2 } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type { MailAction, MailFolder, MailFolderRole, Mailbox, MailSummary } from "@/lib/types";
import { cn } from "@/lib/utils";

import { folderTree, ROLES } from "./folder-pane";

/** What a button asks for: "move" opens the folder picker, "delete" may ask first. */
export type ActionChoice = "delete" | "archive" | "move" | "junk" | "not_junk" | "read" | "unread" | "flag" | "unflag";

export interface ActionEntry {
  choice: ActionChoice;
  label: string;
  icon: LucideIcon;
  pressed?: boolean;
}

const roleOf = (m: MailSummary, folders: MailFolder[]) => folders.find((f) => f.id === m.folder_id)?.role;
const has = (m: MailSummary, role: MailFolderRole, folders: MailFolder[]) =>
  folders.some((f) => f.account_id === m.account_id && f.role === role);

/**
 * Outlook's actions for these messages: Archive where the mailbox has an Archive folder (or is
 * Gmail), Junk where it has a Junk folder, Not junk for mail in Junk, Move within one mailbox.
 */
export function mailActions(targets: MailSummary[], folders: MailFolder[], mailboxes: Mailbox[]): ActionEntry[] {
  if (targets.length === 0) return [];
  const gmail = (m: MailSummary) => mailboxes.find((b) => b.id === m.account_id)?.provider === "google";
  const unread = targets.some((m) => !m.seen);
  const flagged = targets.every((m) => m.flagged);
  const entries: (ActionEntry | false)[] = [
    { choice: "delete", label: "Delete", icon: Trash2 },
    targets.every((m) => has(m, "archive", folders) || gmail(m)) &&
      targets.some((m) => roleOf(m, folders) !== "archive") && { choice: "archive", label: "Archive", icon: Archive },
    targets.every((m) => m.account_id === targets[0].account_id) && { choice: "move", label: "Move to…", icon: FolderInput },
    targets.some((m) => roleOf(m, folders) === "junk")
      ? { choice: "not_junk", label: "Not junk", icon: ShieldCheck }
      : targets.every((m) => has(m, "junk", folders)) && { choice: "junk", label: "Junk", icon: OctagonAlert },
    { choice: unread ? "read" : "unread", label: unread ? "Mark read" : "Mark unread", icon: unread ? MailOpen : Mail },
    { choice: flagged ? "unflag" : "flag", label: flagged ? "Unflag" : "Flag", icon: Flag, pressed: flagged },
  ];
  return entries.filter((e): e is ActionEntry => e !== false);
}

/** Deleting these can't move them to Trash: they are in it, or their mailbox has none. */
export function deletesForever(targets: MailSummary[], folders: MailFolder[]): boolean {
  return targets.every((m) => roleOf(m, folders) === "trash" || !has(m, "trash", folders));
}

const INTO: Partial<Record<MailAction, MailFolderRole>> = { delete: "trash", archive: "archive", junk: "junk" };

/** The messages an action takes away: not those already where it puts them; Not junk, only mail in Junk. */
export function moving(action: MailAction, targets: MailSummary[], folders: MailFolder[], folderId?: string) {
  return targets.filter((m) => {
    const role = roleOf(m, folders);
    if (action === "move") return m.folder_id !== folderId;
    if (action === "not_junk") return role === "junk";
    return role === undefined || role !== INTO[action];
  });
}

export function ActionButtons({
  entries,
  onAction,
  labels = false,
}: {
  entries: ActionEntry[];
  onAction: (choice: ActionChoice) => void;
  labels?: boolean; // text beside each icon; otherwise the name is its tooltip
}) {
  return entries.map(({ choice, label, icon: Icon, pressed }) => (
    <Button
      key={choice}
      variant="ghost"
      size={labels ? "sm" : "icon-sm"}
      aria-label={labels ? undefined : label}
      title={label}
      aria-pressed={pressed}
      onClick={() => onAction(choice)}
    >
      <Icon aria-hidden className={cn(choice === "unflag" && "fill-current text-status-critical")} />
      {labels && label}
    </Button>
  ));
}

/** Outlook's "Move to folder": the mailbox's folders, narrowed by typing; Enter takes the first. */
export function MoveDialog({
  count,
  mailbox,
  folders,
  onMove,
  onClose,
}: {
  count: number;
  mailbox: string;
  folders: MailFolder[]; // the mailbox's
  onMove: (folderId: string) => void;
  onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const words = q.trim().toLowerCase();
  const shown = folderTree(folders).filter(({ folder }) => folder.name.toLowerCase().includes(words));
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Move {count === 1 ? "1 message" : `${count} messages`}</DialogTitle>
          <DialogDescription>To a folder of {mailbox}.</DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (shown[0]) onMove(shown[0].folder.id);
          }}
        >
          <Input
            autoFocus
            aria-label="Search folders"
            placeholder="Search folders"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </form>
        <ul aria-label="Folders" className="-mx-1 max-h-72 space-y-0.5 overflow-y-auto text-sm">
          {shown.map(({ folder, label, depth }) => {
            const Icon = ROLES[folder.role][1];
            return (
              <li key={folder.id}>
                <button
                  type="button"
                  onClick={() => onMove(folder.id)}
                  style={{ paddingLeft: `${0.5 + (words ? 0 : depth) * 0.875}rem` }}
                  className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left outline-none hover:bg-accent focus-visible:bg-accent"
                >
                  <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                  <span className="truncate">{words ? folder.name : label}</span>
                </button>
              </li>
            );
          })}
          {shown.length === 0 && <li className="px-2 py-1.5 text-muted-foreground">No folder matches.</li>}
        </ul>
      </DialogContent>
    </Dialog>
  );
}

/** Asked before mail is deleted for good, as Outlook does in Deleted Items. */
export function DeleteForeverDialog({
  count,
  onDelete,
  onClose,
}: {
  count: number;
  onDelete: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete {count === 1 ? "this message" : `${count} messages`} forever?</DialogTitle>
          <DialogDescription>
            {count === 1 ? "It is" : "They are"} deleted from the mail server for good, without a copy in Trash.
            This can&apos;t be undone.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={onDelete}>
            Delete forever
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
