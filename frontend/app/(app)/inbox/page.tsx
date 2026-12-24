"use client";

import { AlertTriangle } from "lucide-react";
import Link from "next/link";
import { type CSSProperties, useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { useFilters } from "@/components/filter-bar";
import { type Favorite, FolderPane } from "@/components/inbox/folder-pane";
import { useInboxLayout } from "@/components/inbox/layout";
import {
  type Filter,
  type FlagChange,
  MessageList,
  type Sort,
  SORTS,
  useMessageList,
} from "@/components/inbox/message-list";
import { ReadingPane, type ReplyMode, replyOptions } from "@/components/inbox/reading-pane";
import { shortcutFor, ShortcutsDialog } from "@/components/inbox/shortcuts";
import { Splitter } from "@/components/inbox/splitter";
import { StatusBar } from "@/components/inbox/status-bar";
import { Toolbar } from "@/components/inbox/toolbar";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useApi, usePolling } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { AI_LABELS } from "@/lib/format";
import { can } from "@/lib/permissions";
import type { AiLabel, MailFolder, Mailbox, MailMessage } from "@/lib/types";
import { cn } from "@/lib/utils";

const POLL_MS = 60_000; // the server copies new mail every minute
const CHECK_POLL_MS = 3_000; // while "Check for new mail" runs
const CHECK_LIMIT_MS = 60_000;
const ALL = "all"; // phone folder picker value for every Inbox together
const CLEAR_VIEW = { folder: null, scope: null, q: null, unread: null, flagged: null, attachments: null, label: null };
// Pane sizes in pixels: [min, max]
const FOLDER_WIDTH = [160, 400] as const;
const LIST_WIDTH = [280, 720] as const;
const LIST_HEIGHT = [160, 640] as const;

const px = (value: number, [min, max]: readonly [number, number]) => `${Math.min(max, Math.max(min, value))}px`;

function InboxPage() {
  const { currentOrg, me, setMe } = useAuth();
  const { params, update } = useFilters();
  const [layout, setLayout] = useInboxLayout();
  const canChange = can.replyInInbox(currentOrg?.role);

  // The view lives in the URL.
  const folderId = params.get("folder");
  const everywhere = params.get("scope") === "all";
  const q = params.get("q") ?? "";
  const filter: Filter =
    params.get("unread") === "1"
      ? "unread"
      : params.get("flagged") === "1"
        ? "flagged"
        : params.get("attachments") === "1"
          ? "attachments"
          : "all";
  const labelParam = params.get("label") ?? "";
  const label = Object.hasOwn(AI_LABELS, labelParam) ? (labelParam as AiLabel) : null;
  const sortParam = params.get("sort") ?? "";
  const sort: Sort = sortParam !== "date" && Object.hasOwn(SORTS, sortParam) ? (sortParam as Sort) : "date";
  const ascending = params.get("order") === "asc";
  const openId = params.get("message");

  const query = useMemo(
    () => ({
      folder_id: everywhere ? null : folderId,
      scope: everywhere ? "all" : null,
      q: q || null,
      unread: filter === "unread" ? "true" : null,
      flagged: filter === "flagged" ? "true" : null,
      has_attachments: filter === "attachments" ? "true" : null,
      label,
      sort: sort === "date" ? null : sort,
      order: ascending ? "asc" : null,
    }),
    [everywhere, folderId, q, filter, label, sort, ascending],
  );

  const mailboxes = useApi<Mailbox[]>("/inbox/accounts");
  const folders = useApi<MailFolder[]>("/inbox/folders");
  const list = useMessageList(query);
  const message = useApi<MailMessage>(openId ? `/inbox/messages/${openId}` : null);
  const { reload: reloadMailboxes } = mailboxes;
  const { reload: reloadFolders } = folders;
  const { reload: reloadList, patch: patchRow } = list;
  const { reload: reloadMessage } = message;
  const reloadAll = useCallback(() => {
    reloadMailboxes();
    reloadFolders();
    reloadList();
  }, [reloadMailboxes, reloadFolders, reloadList]);
  usePolling(true, reloadAll, POLL_MS);

  // The navigation's unread badge follows the counts shown here, without asking the server again.
  const inboxUnread = (folders.data ?? []).filter((f) => f.role === "inbox").reduce((n, f) => n + f.unread, 0);
  useEffect(() => {
    if (folders.data && me && me.inbox_unread !== inboxUnread) setMe({ ...me, inbox_unread: inboxUnread });
  }, [folders.data, inboxUnread, me, setMe]);

  const readable = (mailboxes.data ?? []).filter((m) => m.has_access);
  const rows = list.rows;
  const opened = message.data?.id === openId ? message.data : undefined;
  const openedBox = readable.find((b) => b.id === opened?.account_id);
  const replies = opened && canChange ? replyOptions(opened, openedBox) : null;

  // With the reading pane off, a click picks a row and Enter or a double-click opens it.
  const [picked, setPicked] = useState<string | null>(null);
  const paneOff = layout.pane === "off";
  const activeId = paneOff ? (openId ?? picked) : openId;
  const target = rows.find((m) => m.id === activeId) ?? (opened?.id === activeId ? opened : undefined);

  const [replying, setReplying] = useState<{ id: string; mode: ReplyMode } | null>(null);
  const replyMode = replying && replying.id === openId ? replying.mode : null;

  // "Check for new mail": wait until each mailbox that was copying has copied again.
  const [checking, setChecking] = useState<{ before: Record<string, string | null> } | null>(null);
  const stillChecking =
    checking !== null &&
    readable.some(
      (m) =>
        Object.hasOwn(checking.before, m.id) &&
        m.last_synced_at === checking.before[m.id] &&
        (m.status === "active" || m.status === "syncing"),
    );
  usePolling(stillChecking, reloadAll, CHECK_POLL_MS);

  async function syncNow() {
    if (stillChecking) return;
    try {
      await api<{ queued: number }>("/inbox/accounts/sync", { method: "POST" });
      const started = { before: Object.fromEntries(readable.map((m) => [m.id, m.last_synced_at])) };
      setChecking(started);
      window.setTimeout(() => setChecking((c) => (c === started ? null : c)), CHECK_LIMIT_MS);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not check for new mail.");
    }
  }

  /** Read and flag marks show at once, then go to the mailbox; a failure puts them back. */
  const change = useCallback(
    (m: { id: string; seen: boolean; flagged: boolean }, body: FlagChange) => {
      patchRow(m.id, body);
      api(`/inbox/messages/${m.id}`, { method: "PATCH", body }).then(
        () => {
          reloadFolders();
          reloadList();
          if (m.id === openId) reloadMessage();
        },
        (err: unknown) => {
          patchRow(m.id, { seen: m.seen, flagged: m.flagged });
          toast.error(err instanceof ApiError ? err.message : "Could not change the message.");
        },
      );
    },
    [patchRow, reloadFolders, reloadList, reloadMessage, openId],
  );

  // Opening a message marks it read, in the mailbox too (best effort). Only on opening, so
  // "Mark unread" sticks.
  const marked = useRef<string | null>(null);
  useEffect(() => {
    if (!opened || marked.current === opened.id) return;
    marked.current = opened.id;
    if (opened.seen || !canChange) return;
    api(`/inbox/messages/${opened.id}`, { method: "PATCH", body: { seen: true } })
      .then(() => {
        patchRow(opened.id, { seen: true });
        reloadFolders();
        reloadList();
        reloadMessage();
      })
      .catch(() => undefined);
  }, [opened, canChange, patchRow, reloadFolders, reloadList, reloadMessage]);

  const view = (changes: Record<string, string | null>) => update({ page: null, message: null, ...changes });
  const open = (id: string) => {
    setPicked(id);
    update({ message: id });
  };
  const close = () => {
    setPicked(openId); // its row stays chosen in the list
    update({ message: null });
  };
  // Phones always open the message: they show the list or the message, never both.
  const select = (id: string) =>
    paneOff && !window.matchMedia("(max-width: 47.99rem)").matches ? setPicked(id) : update({ message: id });

  const listRef = useRef<HTMLUListElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [help, setHelp] = useState(false);
  function moveTo(id: string | undefined) {
    if (!id) return;
    if (paneOff && !openId) setPicked(id);
    else update({ message: id });
    listRef.current?.querySelector<HTMLElement>(`[data-id="${id}"]`)?.focus();
  }

  const onKey = useEffectEvent((event: KeyboardEvent) => {
    const action = readable.length > 0 ? shortcutFor(event) : null;
    if (!action) return;
    const index = rows.findIndex((m) => m.id === activeId);
    switch (action) {
      case "next":
        moveTo(rows[index + 1]?.id);
        break;
      case "previous":
        moveTo(rows[Math.max(index - 1, 0)]?.id);
        break;
      case "first":
        moveTo(rows[0]?.id);
        break;
      case "last":
        moveTo(rows.at(-1)?.id);
        break;
      case "open":
        if (!activeId) return;
        open(activeId);
        break;
      case "close":
        if (!paneOff || !openId) return;
        close();
        break;
      case "read":
      case "unread":
        if (target && canChange) change(target, { seen: action === "read" });
        break;
      case "flag":
        if (target && canChange) change(target, { flagged: !target.flagged });
        break;
      case "reply":
      case "replyAll":
        if (opened && replies?.[action === "reply" ? "reply" : "all"]) {
          setReplying({ id: opened.id, mode: action === "reply" ? "reply" : "all" });
        }
        break; // Ctrl+R never reloads the page here
      case "search":
        searchRef.current?.focus();
        break;
      case "sync":
        void syncNow();
        break;
      case "help":
        setHelp(true);
        break;
    }
    event.preventDefault();
  });
  useEffect(() => {
    const listener = (event: KeyboardEvent) => onKey(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  const manageLink = (
    <Button asChild variant="outline">
      <Link href="/inbox/accounts">Mailboxes</Link>
    </Button>
  );
  const header = (
    <PageHeader title="Master inbox" description="Mail from every mailbox you can read, in one place." actions={manageLink} />
  );

  if (mailboxes.error) return (<>{header}<ErrorState error={mailboxes.error} onRetry={mailboxes.reload} /></>);
  if (!mailboxes.data) return (<>{header}<LoadingState /></>);
  if (readable.length === 0) {
    return (
      <>
        {header}
        {mailboxes.data.length === 0 ? (
          <EmptyState
            title="No mailboxes yet"
            description={
              can.connectMailbox(currentOrg?.role)
                ? "Connect a mailbox to read and answer its mail here."
                : "An analyst, admin or owner can connect mailboxes."
            }
            action={manageLink}
          />
        ) : (
          <EmptyState
            title="No mailbox is shared with you"
            description="Ask whoever connected a mailbox, or an admin, to give you access on the Mailboxes page."
            action={manageLink}
          />
        )}
      </>
    );
  }

  const allFolders = folders.data ?? [];
  const folder = allFolders.find((f) => f.id === folderId);
  const favorite: Favorite | null = q
    ? null
    : everywhere
      ? filter === "flagged"
        ? "flagged"
        : null
      : folderId
        ? null
        : filter === "all"
          ? "inboxes"
          : filter === "unread"
            ? "unread"
            : null;
  const title = q
    ? "Search results"
    : favorite === "unread"
      ? "Unread"
      : favorite === "flagged"
        ? "Flagged"
        : everywhere
          ? "All mail"
          : (folder?.name ?? "All inboxes");
  const toRecipients = new Set(allFolders.filter((f) => f.role === "sent" || f.role === "drafts").map((f) => f.id));
  const signedOut = readable.filter((m) => m.status === "auth_failed");
  const unread =
    q || filter !== "all" || label
      ? null
      : everywhere
        ? allFolders.reduce((n, f) => n + f.unread, 0)
        : folderId
          ? (folder?.unread ?? null)
          : inboxUnread;
  const fullMessage = paneOff && openId !== null; // the message takes the list's place

  return (
    <>
      {header}
      <div
        className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs md:h-[calc(100dvh-13rem)] md:min-h-[32rem]"
        style={
          {
            "--folder-width": px(layout.folderWidth, FOLDER_WIDTH),
            "--list-width": px(layout.listWidth, LIST_WIDTH),
            "--list-height": px(layout.listHeight, LIST_HEIGHT),
          } as CSSProperties
        }
      >
        <Toolbar
          target={target}
          canReply={Boolean(replies?.reply) && !replyMode}
          canReplyAll={Boolean(replies?.all) && !replyMode}
          canChange={canChange}
          onReply={(mode) => opened && setReplying({ id: opened.id, mode })}
          onChange={(body) => target && change(target, body)}
          q={q}
          scope={everywhere ? "all" : "folder"}
          onSearch={(text) => view({ q: text || null })}
          onScope={(scope) => view({ scope: scope === "all" ? "all" : null })}
          searchRef={searchRef}
          layout={layout}
          onLayout={setLayout}
          checking={stillChecking}
          onSync={() => void syncNow()}
          onHelp={() => setHelp(true)}
        />
        {signedOut.length > 0 && (
          // Inside the frame, like Outlook's infobar, so the panes keep their height.
          <p role="alert" className="flex items-center gap-2 border-b bg-status-warning/10 px-3 py-1.5 text-xs">
            <AlertTriangle className="size-3.5 shrink-0 text-status-warning" aria-hidden />
            {signedOut.map((m) => m.email_address).join(", ")} can&apos;t sign in, so new mail isn&apos;t arriving.
            Reconnect {signedOut.length === 1 ? "it" : "them"} on the Mailboxes page.
          </p>
        )}
        <div className="flex min-h-0 flex-1">
          <FolderPane
            className={cn("hidden shrink-0 md:flex", layout.railed ? "w-14" : "w-(--folder-width)")}
            mailboxes={readable}
            folders={allFolders}
            folderId={everywhere ? null : folderId}
            favorite={favorite}
            closed={layout.closed}
            railed={layout.railed}
            onFolder={(id) => view({ ...CLEAR_VIEW, folder: id })}
            onFavorite={(f) =>
              view({
                ...CLEAR_VIEW,
                unread: f === "unread" ? "1" : null,
                flagged: f === "flagged" ? "1" : null,
                scope: f === "flagged" ? "all" : null,
              })
            }
            onToggleMailbox={(id) =>
              setLayout({
                closed: layout.closed.includes(id) ? layout.closed.filter((c) => c !== id) : [...layout.closed, id],
              })
            }
            onRail={(railed) => setLayout({ railed })}
          />
          {!layout.railed && (
            <Splitter
              className="max-md:hidden"
              label="Resize the folder pane"
              size={layout.folderWidth}
              min={FOLDER_WIDTH[0]}
              max={FOLDER_WIDTH[1]}
              onResize={(folderWidth) => setLayout({ folderWidth })}
            />
          )}
          <div className={cn("flex min-w-0 flex-1", layout.pane === "bottom" && "md:flex-col")}>
            <MessageList
              className={cn(
                "flex-1",
                openId && "max-md:hidden", // phones show the list or the message
                layout.pane === "right" && "md:w-(--list-width) md:flex-none",
                layout.pane === "bottom" && "md:h-(--list-height) md:flex-none",
                fullMessage && "md:hidden",
              )}
              title={title}
              list={list}
              viewKey={JSON.stringify(query)}
              activeId={activeId}
              onSelect={select}
              onOpen={open}
              canChange={canChange}
              onChange={change}
              density={layout.density}
              sort={sort}
              ascending={ascending}
              onSort={(s, asc) => update({ sort: s === "date" ? null : s, order: asc ? "asc" : null })}
              filter={filter}
              onFilter={(f) =>
                view({
                  unread: f === "unread" ? "1" : null,
                  flagged: f === "flagged" ? "1" : null,
                  attachments: f === "attachments" ? "1" : null,
                })
              }
              label={label}
              onLabel={(l) => view({ label: l })}
              toRecipients={(m) => toRecipients.has(m.folder_id)}
              showMailbox={readable.length > 1 && (everywhere || !folderId)}
              searching={Boolean(q)}
              listRef={listRef}
              header={
                <div className="md:hidden">
                  <Select
                    value={everywhere ? ALL : (folderId ?? ALL)}
                    onValueChange={(v) => view({ ...CLEAR_VIEW, folder: v === ALL ? null : v })}
                  >
                    <SelectTrigger aria-label="Folder" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={ALL}>All inboxes</SelectItem>
                      {readable.flatMap((box) =>
                        allFolders
                          .filter((f) => f.account_id === box.id)
                          .map((f) => (
                            <SelectItem key={f.id} value={f.id}>
                              {box.display_name ?? box.email_address} · {f.name}
                            </SelectItem>
                          )),
                      )}
                    </SelectContent>
                  </Select>
                </div>
              }
            />
            {!paneOff && (
              <Splitter
                className="max-md:hidden"
                horizontal={layout.pane === "bottom"}
                label="Resize the message list"
                size={layout.pane === "bottom" ? layout.listHeight : layout.listWidth}
                min={(layout.pane === "bottom" ? LIST_HEIGHT : LIST_WIDTH)[0]}
                max={(layout.pane === "bottom" ? LIST_HEIGHT : LIST_WIDTH)[1]}
                onResize={(size) => setLayout(layout.pane === "bottom" ? { listHeight: size } : { listWidth: size })}
              />
            )}
            <article
              aria-label="Message"
              className={cn(
                "flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto",
                !openId && "max-md:hidden",
                paneOff && !openId && "md:hidden",
              )}
            >
              {openId ? (
                <ReadingPane
                  key={openId}
                  message={message}
                  mailbox={readable.find((b) => b.id === message.data?.account_id)}
                  canChange={canChange}
                  replying={replyMode}
                  onReply={(mode) => setReplying(mode ? { id: openId, mode } : null)}
                  onSent={() => {
                    setReplying(null);
                    patchRow(openId, { answered: true });
                    reloadMessage();
                    reloadFolders();
                    reloadList();
                  }}
                  onChange={(body) => opened && change(opened, body)}
                  onBack={close}
                  backOnDesktop={paneOff}
                />
              ) : (
                <p className="m-auto p-6 text-sm text-muted-foreground">Choose a message to read it.</p>
              )}
            </article>
          </div>
        </div>
        <StatusBar items={list.total} unread={unread} mailboxes={readable} checking={stillChecking} />
      </div>
      <ShortcutsDialog open={help} onOpenChange={setHelp} />
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <InboxPage />
    </RequireOrg>
  );
}
