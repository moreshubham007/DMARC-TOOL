"use client";

import {
  AlertTriangle,
  Archive,
  CalendarClock,
  ChevronDown,
  ChevronRight,
  FileText,
  Flag,
  Folder,
  Inbox,
  type LucideIcon,
  Mail,
  OctagonAlert,
  PanelLeftClose,
  PanelLeftOpen,
  Send,
  Trash2,
} from "lucide-react";
import { type CSSProperties, useState } from "react";

import { Button } from "@/components/ui/button";
import type { MailFolder, MailFolderRole, Mailbox } from "@/lib/types";
import { cn } from "@/lib/utils";

import { Avatar, tint } from "./colors";

export type Favorite = "inboxes" | "unread" | "flagged" | "scheduled";

export const ROLES: Record<MailFolderRole, [rank: number, icon: LucideIcon, color?: string]> = {
  inbox: [0, Inbox, "var(--series-pass)"],
  drafts: [1, FileText, "var(--metric-pink)"],
  sent: [2, Send, "var(--metric-teal)"],
  archive: [3, Archive, "var(--metric-blue)"],
  junk: [4, OctagonAlert, "var(--status-warning)"],
  trash: [5, Trash2],
  other: [6, Folder],
};

/**
 * One mailbox's folders in Outlook's order (Inbox, Drafts, Sent, Archive, Junk, Trash, then
 * the rest A to Z), as a tree: "Projects/Alpha" goes under "Projects" when that folder exists.
 */
export function folderTree(folders: MailFolder[]): { folder: MailFolder; label: string; depth: number }[] {
  const byName = new Map(folders.map((f) => [f.name, f]));
  const parent = (f: MailFolder) => {
    if (f.role !== "other") return undefined; // Inbox, Sent and the like stay at the top
    const parts = f.name.split("/");
    for (let i = parts.length - 1; i > 0; i--) {
      const found = byName.get(parts.slice(0, i).join("/"));
      if (found) return found;
    }
  };
  const children = new Map<string | undefined, MailFolder[]>();
  for (const f of folders) {
    const key = parent(f)?.id;
    children.set(key, [...(children.get(key) ?? []), f]);
  }
  const order = (a: MailFolder, b: MailFolder) =>
    ROLES[a.role][0] - ROLES[b.role][0] || a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
  const tree: { folder: MailFolder; label: string; depth: number }[] = [];
  const walk = (id: string | undefined, depth: number, prefix: string) => {
    for (const folder of (children.get(id) ?? []).sort(order)) {
      tree.push({ folder, label: prefix ? folder.name.slice(prefix.length + 1) : folder.name, depth });
      walk(folder.id, depth + 1, folder.name);
    }
  };
  walk(undefined, 0, "");
  return tree;
}

function FolderButton({
  icon: Icon,
  color,
  label,
  count,
  items = false,
  depth = 0,
  active,
  railed = false,
  drop,
  onClick,
}: {
  icon: LucideIcon;
  color?: string; // the icon's, and the open folder's; grey without
  label: string;
  count: number;
  items?: boolean; // count is every message, not the unread ones
  depth?: number;
  active: boolean;
  railed?: boolean;
  drop?: { allowed: boolean; onDrop: () => void }; // while messages are dragged
  onClick: () => void;
}) {
  const [over, setOver] = useState(false);
  const target = drop?.allowed ? drop : undefined;
  return (
    <button
      type="button"
      onClick={onClick}
      onDragOver={
        target &&
        ((e) => {
          e.preventDefault(); // without this the browser shows the drop as not allowed
          e.dataTransfer.dropEffect = "move";
        })
      }
      onDragEnter={target && (() => setOver(true))}
      onDragLeave={target && (() => setOver(false))}
      onDrop={
        target &&
        ((e) => {
          e.preventDefault();
          setOver(false);
          target.onDrop();
        })
      }
      aria-current={active ? "true" : undefined}
      aria-label={railed ? (count > 0 ? `${label}, ${count} ${items ? "items" : "unread"}` : label) : undefined}
      title={railed ? label : undefined}
      style={{
        paddingLeft: railed ? undefined : `${0.375 + depth * 0.875}rem`,
        background: active && color ? tint(color, 14) : undefined,
      }}
      className={cn(
        "flex w-full items-center gap-2 rounded-lg px-1.5 py-1 text-left transition-colors hover:bg-accent",
        railed && "justify-center",
        active && "bg-accent font-semibold",
        drop && "*:pointer-events-none", // entering the icon or label isn't leaving the folder
        drop && !drop.allowed && "opacity-40",
        target && over && "bg-accent ring-2 ring-primary ring-inset",
      )}
    >
      <span
        aria-hidden
        className="flex size-6 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground"
        style={color ? { color, background: tint(color, active ? 24 : 12) } : undefined}
      >
        <Icon className="size-3.5" />
      </span>
      {!railed && (
        <>
          <span className="flex-1 truncate">{label}</span>
          {count > 0 && (
            <span className={cn("text-xs", items ? "text-muted-foreground" : "rounded-full bg-primary/10 px-1.5 font-semibold text-primary")}>
              {count}
              <span className="sr-only">{items ? " items" : " unread"}</span>
            </span>
          )}
        </>
      )}
    </button>
  );
}

export function FolderPane({
  mailboxes,
  folders,
  folderId,
  favorite,
  scheduled,
  closed,
  railed,
  onFolder,
  onFavorite,
  onToggleMailbox,
  onRail,
  dragging,
  onDropTo,
  className,
  style,
}: {
  mailboxes: Mailbox[];
  folders: MailFolder[];
  folderId: string | null;
  favorite: Favorite | null;
  scheduled: number; // the user's mail waiting to go out
  closed: string[];
  railed: boolean;
  onFolder: (id: string) => void;
  onFavorite: (favorite: Favorite) => void;
  onToggleMailbox: (id: string) => void;
  onRail: (railed: boolean) => void;
  dragging: string | null; // the mailbox of the messages being dragged ("" for several)
  onDropTo: (folderId: string) => void;
  className?: string;
  style?: CSSProperties;
}) {
  const inboxUnread = folders.filter((f) => f.role === "inbox").reduce((n, f) => n + f.unread, 0);
  const favorites: [Favorite, LucideIcon, string, number, string][] = [
    ["inboxes", Inbox, "All inboxes", inboxUnread, "var(--series-pass)"],
    ["unread", Mail, "Unread", inboxUnread, "var(--metric-blue)"],
    ["flagged", Flag, "Flagged", 0, "var(--status-critical)"],
    ["scheduled", CalendarClock, "Scheduled", scheduled, "var(--metric-teal)"],
  ];

  return (
    <nav aria-label="Folders" className={cn("flex-col gap-3 overflow-y-auto p-2 text-sm", className)} style={style}>
      <div className={cn("flex items-center", railed ? "justify-center" : "justify-between")}>
        {!railed && <span className="px-2 text-xs font-semibold text-muted-foreground">Favorites</span>}
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={railed ? "Show the folder pane" : "Narrow the folder pane"}
          title={railed ? "Show the folder pane" : "Narrow the folder pane"}
          onClick={() => onRail(!railed)}
        >
          {railed ? <PanelLeftOpen /> : <PanelLeftClose />}
        </Button>
      </div>
      <div className="space-y-0.5">
        {favorites.map(([value, icon, label, count, color]) => (
          <FolderButton
            key={value}
            icon={icon}
            color={color}
            label={label}
            count={count}
            items={value === "scheduled"}
            railed={railed}
            active={favorite === value}
            onClick={() => onFavorite(value)}
          />
        ))}
      </div>
      {!railed &&
        mailboxes.map((box) => {
          const open = !closed.includes(box.id);
          return (
            <div key={box.id} role="group" aria-labelledby={`mailbox-${box.id}`}>
              <button
                type="button"
                id={`mailbox-${box.id}`}
                aria-expanded={open}
                onClick={() => onToggleMailbox(box.id)}
                className="flex w-full items-center gap-1 rounded-md p-1 text-left text-xs font-semibold text-muted-foreground hover:bg-accent"
              >
                {open ? <ChevronDown className="size-3.5" aria-hidden /> : <ChevronRight className="size-3.5" aria-hidden />}
                <Avatar
                  name={box.display_name ?? box.email_address}
                  address={box.email_address}
                  className="mr-0.5 size-5 text-[0.625rem]"
                />
                <span className="flex-1 truncate">{box.display_name ?? box.email_address}</span>
                {box.status === "auth_failed" && (
                  <AlertTriangle role="img" aria-label="Can't sign in" className="size-3.5 text-status-warning" />
                )}
              </button>
              {open && (
                <div className="space-y-0.5">
                  {folderTree(folders.filter((f) => f.account_id === box.id)).map(({ folder, label, depth }) => (
                    <FolderButton
                      key={folder.id}
                      icon={ROLES[folder.role][1]}
                      color={ROLES[folder.role][2]}
                      label={label}
                      // As in Outlook, Drafts counts what is waiting there.
                      count={folder.role === "drafts" ? folder.total : folder.unread}
                      items={folder.role === "drafts"}
                      depth={depth}
                      active={folderId === folder.id}
                      // Mail moves only within its own mailbox, as on the mail server.
                      drop={
                        dragging === null
                          ? undefined
                          : { allowed: dragging === folder.account_id, onDrop: () => onDropTo(folder.id) }
                      }
                      onClick={() => onFolder(folder.id)}
                    />
                  ))}
                </div>
              )}
            </div>
          );
        })}
    </nav>
  );
}
