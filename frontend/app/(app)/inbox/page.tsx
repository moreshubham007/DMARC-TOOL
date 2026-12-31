"use client";

import { AlertTriangle, Forward, Reply, ReplyAll } from "lucide-react";
import Link from "next/link";
import { type CSSProperties, useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { useFilters } from "@/components/filter-bar";
import { Avatar } from "@/components/inbox/colors";
import { type ComposeMode, Composer, type Written } from "@/components/inbox/composer";
import { FairyMail } from "@/components/inbox/fairy-mail";
import { type Favorite, FolderPane } from "@/components/inbox/folder-pane";
import { useInboxLayout } from "@/components/inbox/layout";
import {
  type ActionChoice,
  ActionButtons,
  type ActionEntry,
  DeleteForeverDialog,
  deletesForever,
  mailActions,
  MoveDialog,
  moving,
} from "@/components/inbox/mail-actions";
import { type Filter, MessageList, type SelectHow, sender, type Sort, SORTS, useMessageList } from "@/components/inbox/message-list";
import { OutboxBar, type Outgoing, useOutbox } from "@/components/inbox/outbox";
import { cantSendFrom, ReadingPane, replyOptions } from "@/components/inbox/reading-pane";
import { hasProblem, ScheduledView } from "@/components/inbox/scheduled";
import { shortcutFor, ShortcutsDialog } from "@/components/inbox/shortcuts";
import { SignaturesDialog } from "@/components/inbox/signatures";
import { Splitter } from "@/components/inbox/splitter";
import { StatusBar } from "@/components/inbox/status-bar";
import { Toolbar } from "@/components/inbox/toolbar";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { ContextMenuItem, ContextMenuSeparator } from "@/components/ui/context-menu";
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
import type { AiLabel, MailAction, MailFolder, Mailbox, MailMessage, MailSignature, MailSummary, ScheduledMail } from "@/lib/types";
import { cn } from "@/lib/utils";

const POLL_MS = 60_000; // the server copies new mail every minute
const CHECK_POLL_MS = 3_000; // while "Check for new mail" runs
const CHECK_LIMIT_MS = 60_000;
const ALL = "all"; // phone folder picker values: every Inbox together, and mail to send later
const SCHEDULED = "scheduled";
const SCHEDULED_POLL_MS = 5_000; // while one is being sent
const NO_ROWS: MailSummary[] = [];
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
  const sort: Sort = Object.hasOwn(SORTS, sortParam) && (q || sortParam !== "relevance") ? (sortParam as Sort) : "date";
  const ascending = params.get("order") === "asc";
  const openId = params.get("message");
  const scheduledView = params.get("scheduled") === "1"; // in place of the list and the message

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
      conversations: layout.conversations ? "true" : null,
    }),
    [everywhere, folderId, q, filter, label, sort, ascending, layout.conversations],
  );

  const mailboxes = useApi<Mailbox[]>("/inbox/accounts");
  const folders = useApi<MailFolder[]>("/inbox/folders");
  const list = useMessageList(query);
  const message = useApi<MailMessage>(openId ? `/inbox/messages/${openId}` : null);
  // Listed as conversations, the open message comes with the rest of its conversation.
  const thread = useApi<MailSummary[]>(layout.conversations && openId ? `/inbox/messages/${openId}/thread` : null);
  const scheduled = useApi<ScheduledMail[]>("/inbox/scheduled");
  const { reload: reloadScheduled } = scheduled;
  const { reload: reloadMailboxes } = mailboxes;
  const { reload: reloadFolders } = folders;
  const { reload: reloadList, patch: patchRow, take: takeRows } = list;
  const { reload: reloadMessage } = message;
  const { reload: reloadThread } = thread;
  const reloadAll = useCallback(() => {
    reloadMailboxes();
    reloadFolders();
    reloadList();
    reloadThread();
    reloadScheduled();
  }, [reloadMailboxes, reloadFolders, reloadList, reloadThread, reloadScheduled]);
  const whole = layout.conversations || undefined; // actions take each row's conversation in its folder
  usePolling(true, reloadAll, POLL_MS);
  usePolling(Boolean(scheduled.data?.some((m) => m.status === "sending")), reloadScheduled, SCHEDULED_POLL_MS);

  // The navigation's unread badge follows the counts shown here, without asking the server again.
  const inboxUnread = (folders.data ?? []).filter((f) => f.role === "inbox").reduce((n, f) => n + f.unread, 0);
  useEffect(() => {
    if (folders.data && me && me.inbox_unread !== inboxUnread) setMe({ ...me, inbox_unread: inboxUnread });
  }, [folders.data, inboxUnread, me, setMe]);

  const readable = (mailboxes.data ?? []).filter((m) => m.has_access);
  const sendable = readable.filter((m) => !cantSendFrom(m));
  const canWrite = canChange && sendable.length > 0;
  const signatures = useApi<MailSignature[]>(canWrite ? "/inbox/signatures" : null);
  const [signing, setSigning] = useState<string | null>(null); // the mailbox the signatures dialog shows first
  const allFolders = folders.data ?? [];
  const rows = scheduledView ? NO_ROWS : list.rows; // so no key or button acts on hidden mail
  const opened = message.data?.id === openId ? message.data : undefined;
  const openedBox = readable.find((b) => b.id === opened?.account_id);
  const replies = opened && canChange ? replyOptions(opened, openedBox) : null;

  // With the reading pane off, a click or Enter opens a row; this is the one chosen without opening.
  const [picked, setPicked] = useState<string | null>(null);
  const paneOff = layout.pane === "off";
  const activeId = paneOff ? (openId ?? picked) : openId;
  const target = rows.find((m) => m.id === activeId) ?? (opened?.id === activeId ? opened : undefined);

  // Several messages chosen with Ctrl/Shift+click, the checkboxes or Ctrl+A, in this view only.
  // With one, the message is simply open (or picked, with the reading pane off).
  const viewKey = JSON.stringify(query);
  const [selection, setSelection] = useState<{ key: string; ids: string[]; anchor: string | null }>({
    key: "",
    ids: [],
    anchor: null,
  });
  const chosen = selection.key === viewKey ? selection.ids.filter((id) => rows.some((m) => m.id === id)) : [];
  const many = chosen.length > 1;
  const anchor = (selection.key === viewKey && selection.anchor) || activeId; // where Shift+click starts
  const targets: MailSummary[] = many ? rows.filter((m) => chosen.includes(m.id)) : target ? [target] : [];
  const entries = canChange ? mailActions(targets, allFolders, readable) : [];
  const clearSelection = () => setSelection({ key: viewKey, ids: [], anchor: null });
  const [toMove, setToMove] = useState<MailSummary[] | null>(null);
  const [toDelete, setToDelete] = useState<MailSummary[] | null>(null); // forever, once confirmed
  const [dragged, setDragged] = useState<MailSummary[] | null>(null);
  const [menuFor, setMenuFor] = useState<string | null>(null); // the row right-clicked

  // Mail being written: a reply or forward of the open message, above it, or new mail in its
  // place. It belongs to the message open when it began, and closes (kept as a draft) on leaving it.
  const [composing, setComposing] = useState<{ mode: ComposeMode; at: string | null; restored?: Written } | null>(null);
  const writing = composing?.mode === "new" && composing.at === openId;
  const answering = composing && composing.mode !== "new" && composing.at === openId ? composing.mode : null;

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

  // Opening a message marks it read, in the mailbox too (best effort). Only on opening, so
  // "Mark unread" sticks. A conversation's row is unread while any of its messages is.
  const marked = useRef<string | null>(null);
  useEffect(() => {
    if (!opened || marked.current === opened.id) return;
    marked.current = opened.id;
    if ((rows.find((r) => r.id === opened.id) ?? opened).seen || !canChange) return;
    (whole
      ? api("/inbox/messages/actions", { method: "POST", body: { ids: [opened.id], action: "read", whole_threads: true } })
      : api(`/inbox/messages/${opened.id}`, { method: "PATCH", body: { seen: true } })
    )
      .then(() => {
        patchRow(opened.id, { seen: true });
        reloadFolders();
        reloadList();
        reloadMessage();
      })
      .catch(() => undefined);
  }, [opened, rows, whole, canChange, patchRow, reloadFolders, reloadList, reloadMessage]);

  const view = (changes: Record<string, string | null>) => update({ page: null, message: null, scheduled: null, ...changes });
  // Phones show the list or the message, never both, as with the reading pane off.
  const onPhone = () => window.matchMedia("(max-width: 47.99rem)").matches;
  const fromList = useRef(false); // the browser's previous page is the list the message covers
  const open = (id: string) => {
    setPicked(id);
    // A message that covers the list is a page of its own, so the browser's Back returns to the list.
    const push = !openId && (paneOff || onPhone());
    if (!openId) fromList.current = push;
    update({ message: id, scheduled: null }, { push });
  };
  const close = () => {
    setPicked(openId); // its row stays chosen in the list
    if (fromList.current) window.history.back();
    else update({ message: null });
  };
  /** New mail, or a reply or forward of message `id` (the open one when not given). */
  function compose(mode: ComposeMode, id?: string, restored?: Written) {
    if (id && id !== openId) open(id);
    else if (scheduledView) update({ scheduled: null });
    setComposing({ mode, at: mode === "new" ? openId : (id ?? openId), restored });
  }
  const outbox = useOutbox(({ mode, messageId }) => {
    if (messageId) {
      patchRow(messageId, mode === "forward" ? { forwarded: true } : { answered: true });
      reloadMessage();
    }
    reloadFolders();
    reloadList();
  });
  const composer = {
    mailboxes: sendable,
    signatures: signatures.data,
    onSignatures: showSignatures,
    restored: composing?.restored,
    onClose: () => setComposing(null),
    onSend: (mail: Outgoing) => {
      setComposing(null);
      outbox.send(mail);
    },
    onScheduled: () => {
      setComposing(null);
      reloadScheduled();
    },
  };
  function showSignatures(accountId: string) {
    if (signatures.data) setSigning(accountId);
    else {
      toast.error("Your signatures couldn't be loaded. Try again.");
      signatures.reload();
    }
  }

  /**
   * A click opens one message, Ctrl+click adds or removes one, Shift+click picks a range. With the
   * reading pane off, only a plain click opens it (`opens`); the rest choose its row.
   */
  function selectRow(id: string, { add, range }: SelectHow, opens = !add && !range) {
    const at = (x: string | null) => rows.findIndex((m) => m.id === x);
    let ids = [id];
    if (range) {
      const [a, b] = [at(anchor) < 0 ? at(id) : at(anchor), at(id)];
      ids = rows.slice(Math.min(a, b), Math.max(a, b) + 1).map((m) => m.id);
    } else if (add) {
      const base = many ? chosen : activeId ? [activeId] : [];
      ids = base.includes(id) ? base.filter((x) => x !== id) : [...base, id];
    }
    setSelection({ key: viewKey, ids: ids.length > 1 ? ids : [], anchor: range ? anchor : id });
    if (ids.length === 1) {
      if (opens || !paneOff || onPhone()) open(ids[0]);
      else setPicked(ids[0]);
    }
    if (ids.length === 0) {
      setPicked(null); // its last message was taken out of the selection
      update({ message: null });
    }
  }

  const listRef = useRef<HTMLUListElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [help, setHelp] = useState(false);
  function moveTo(id: string | undefined, focus = true) {
    if (!id) return;
    clearSelection();
    if (paneOff && !openId) setPicked(id);
    else update({ message: id });
    if (focus) listRef.current?.querySelector<HTMLElement>(`[data-id="${id}"]`)?.focus();
  }

  /** Read and flag marks show at once, then go to the mailbox; a failure puts them back. */
  function mark(action: "read" | "unread" | "flag" | "unflag", targets: MailSummary[]) {
    const seen = action === "read" || action === "unread";
    const on = action === "read" || action === "flag";
    for (const m of targets) patchRow(m.id, seen ? { seen: on } : { flagged: on });
    const body = { ids: targets.map((m) => m.id), action, whole_threads: whole };
    api("/inbox/messages/actions", { method: "POST", body }).then(
      () => {
        reloadFolders();
        reloadList();
        if (targets.some((m) => m.id === openId)) reloadMessage();
      },
      (err: unknown) => {
        for (const m of targets) patchRow(m.id, seen ? { seen: m.seen } : { flagged: m.flagged });
        toast.error(err instanceof ApiError ? err.message : "Could not change the messages.");
      },
    );
  }

  /** As in Outlook, mail leaves the list at once and the next message opens; an error brings it back. */
  function act(action: MailAction, targets: MailSummary[], folderId?: string) {
    const ids = moving(action, targets, allFolders, folderId).map((m) => m.id);
    if (ids.length === 0) return;
    clearSelection();
    if (activeId && ids.includes(activeId)) {
      const at = rows.findIndex((m) => m.id === activeId);
      const stays = (m: MailSummary) => !ids.includes(m.id);
      const next = rows.slice(at + 1).find(stays) ?? rows.slice(0, Math.max(at, 0)).reverse().find(stays);
      if (next) moveTo(next.id, Boolean(listRef.current?.contains(document.activeElement)));
      else {
        setPicked(null);
        update({ message: null });
      }
    }
    const settle = takeRows(ids);
    const body = { ids, action, folder_id: folderId, whole_threads: whole };
    api("/inbox/messages/actions", { method: "POST", body }).then(
      () => {
        settle(true);
        reloadAll();
      },
      (err: unknown) => {
        settle(false);
        toast.error(err instanceof ApiError ? err.message : "Could not change the messages.");
        reloadAll();
      },
    );
  }

  /** A button, menu item or key asked for `choice` on these messages. */
  function run(choice: ActionChoice, targets: MailSummary[]) {
    if (targets.length === 0) return;
    if (choice === "read" || choice === "unread" || choice === "flag" || choice === "unflag") mark(choice, targets);
    else if (choice === "move") {
      if (targets.every((m) => m.account_id === targets[0].account_id)) setToMove(targets);
    } else if (choice === "delete" && deletesForever(targets, allFolders)) setToDelete(targets);
    else act(choice, targets);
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
        if (canChange) run(action, targets);
        break;
      case "flag":
        if (canChange) run(targets.every((m) => m.flagged) ? "unflag" : "flag", targets);
        break;
      case "delete":
      case "move":
        if (!canChange || targets.length === 0) return;
        run(action, targets);
        break;
      case "deleteForever":
        if (!canChange || targets.length === 0) return;
        setToDelete(targets);
        break;
      case "selectAll":
        if (!canChange || rows.length === 0) return;
        setSelection({ key: viewKey, ids: rows.map((m) => m.id), anchor: null });
        break;
      case "reply":
      case "replyAll":
      case "forward": {
        const mode = action === "reply" ? "reply" : action === "replyAll" ? "all" : "forward";
        if (!many && opened && replies?.[mode]) compose(mode);
        break; // Ctrl+R never reloads the page here
      }
      case "new":
        if (!canWrite) return;
        compose("new");
        break;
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
  // Not shown, to leave the room to the mail; the navigation names the page and links to Mailboxes.
  const header = <h1 className="sr-only">Master inbox</h1>;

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

  const folder = allFolders.find((f) => f.id === folderId);
  const favorite: Favorite | null = scheduledView
    ? "scheduled"
    : q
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
  const fullMessage = paneOff && (openId !== null || writing); // the message takes the list's place
  const boxName = (id: string) => {
    const box = readable.find((b) => b.id === id);
    return box?.display_name ?? box?.email_address ?? "";
  };
  // The right-click menu acts on the selection when the row is in it, otherwise on the row.
  const menuTargets = menuFor && many && chosen.includes(menuFor) ? targets : rows.filter((m) => m.id === menuFor);
  const menuActions = mailActions(menuTargets, allFolders, readable);
  const menuDelete = menuActions.find((e) => e.choice === "delete"); // last, as in Outlook: away from the pointer
  const menuItem = ({ choice, label, icon: Icon }: ActionEntry) => (
    <ContextMenuItem
      key={choice}
      variant={choice === "delete" ? "destructive" : "default"}
      onSelect={() => run(choice, menuTargets)}
    >
      <Icon aria-hidden />
      {label}
    </ContextMenuItem>
  );
  const menu = (
    <>
      {menuTargets.length === 1 && !cantSendFrom(readable.find((b) => b.id === menuTargets[0].account_id)) && (
        <>
          <ContextMenuItem onSelect={() => compose("reply", menuTargets[0].id)}>
            <Reply aria-hidden />
            Reply
          </ContextMenuItem>
          <ContextMenuItem onSelect={() => compose("all", menuTargets[0].id)}>
            <ReplyAll aria-hidden />
            Reply all
          </ContextMenuItem>
          <ContextMenuItem onSelect={() => compose("forward", menuTargets[0].id)}>
            <Forward aria-hidden />
            Forward
          </ContextMenuItem>
          <ContextMenuSeparator />
        </>
      )}
      {menuActions.filter((e) => e !== menuDelete).map(menuItem)}
      {menuDelete && (
        <>
          <ContextMenuSeparator />
          {menuItem(menuDelete)}
        </>
      )}
    </>
  );

  const troubled = (scheduled.data ?? []).filter(hasProblem).length;
  const folderSelect = (
    <div className="md:hidden">
      <Select
        value={scheduledView ? SCHEDULED : everywhere ? ALL : (folderId ?? ALL)}
        onValueChange={(v) =>
          view({ ...CLEAR_VIEW, folder: v === ALL || v === SCHEDULED ? null : v, scheduled: v === SCHEDULED ? "1" : null })
        }
      >
        <SelectTrigger aria-label="Folder" className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All inboxes</SelectItem>
          <SelectItem value={SCHEDULED}>Scheduled</SelectItem>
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
  );

  return (
    <>
      {header}
      <OutboxBar
        held={outbox.held}
        onOpen={(mail) => outbox.takeBack(mail) && compose(mail.mode, mail.messageId ?? undefined, mail.written)}
      />
      <div
        className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs md:-my-4 md:h-[calc(100dvh-5rem)] md:min-h-[32rem]"
        style={
          {
            "--folder-width": px(layout.folderWidth, FOLDER_WIDTH),
            "--list-width": px(layout.listWidth, LIST_WIDTH),
            "--list-height": px(layout.listHeight, LIST_HEIGHT),
          } as CSSProperties
        }
      >
        <Toolbar
          entries={entries}
          onAction={(choice) => run(choice, targets)}
          canWrite={canWrite}
          canReply={Boolean(replies?.reply) && !answering && !many}
          canReplyAll={Boolean(replies?.all) && !answering && !many}
          canForward={Boolean(replies?.forward) && !answering && !many}
          canChange={canChange}
          onCompose={(mode) => compose(mode)}
          onSignatures={canWrite ? () => showSignatures(sendable[0].id) : undefined}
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
        {troubled > 0 && !scheduledView && (
          <p role="alert" className="flex items-center gap-2 border-b bg-status-warning/10 px-3 py-1.5 text-xs">
            <AlertTriangle className="size-3.5 shrink-0 text-status-warning" aria-hidden />
            {troubled === 1 ? "A scheduled email needs" : `${troubled} scheduled emails need`} your attention.
            <Button variant="link" size="xs" className="h-auto p-0" onClick={() => view({ ...CLEAR_VIEW, scheduled: "1" })}>
              Show
            </Button>
          </p>
        )}
        <div className="flex min-h-0 flex-1">
          <FolderPane
            className={cn("hidden shrink-0 md:flex", layout.railed ? "w-14" : "w-(--folder-width)")}
            mailboxes={readable}
            folders={allFolders}
            folderId={everywhere ? null : folderId}
            favorite={favorite}
            scheduled={scheduled.data?.length ?? 0}
            closed={layout.closed}
            railed={layout.railed}
            onFolder={(id) => view({ ...CLEAR_VIEW, folder: id })}
            onFavorite={(f) =>
              view({
                ...CLEAR_VIEW,
                unread: f === "unread" ? "1" : null,
                flagged: f === "flagged" ? "1" : null,
                scope: f === "flagged" ? "all" : null,
                scheduled: f === "scheduled" ? "1" : null,
              })
            }
            onToggleMailbox={(id) =>
              setLayout({
                closed: layout.closed.includes(id) ? layout.closed.filter((c) => c !== id) : [...layout.closed, id],
              })
            }
            onRail={(railed) => setLayout({ railed })}
            // Mail moves only within its mailbox: "" when the dragged messages are in several.
            dragging={dragged && (dragged.every((m) => m.account_id === dragged[0].account_id) ? dragged[0].account_id : "")}
            onDropTo={(id) => {
              if (dragged) act("move", dragged, id);
              setDragged(null);
            }}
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
          {scheduledView && <ScheduledView scheduled={scheduled} header={folderSelect} />}
          <div className={cn("flex min-w-0 flex-1", layout.pane === "bottom" && "md:flex-col", scheduledView && "hidden")}>
            <MessageList
              className={cn(
                "flex-1",
                (openId || writing) && "max-md:hidden", // phones show the list or the message
                layout.pane === "right" && "md:w-(--list-width) md:flex-none",
                layout.pane === "bottom" && "md:h-(--list-height) md:flex-none",
                fullMessage && "md:hidden",
              )}
              title={title}
              list={list}
              viewKey={viewKey}
              activeId={activeId}
              chosen={many ? chosen : []}
              onSelect={selectRow}
              canChange={canChange}
              onAction={(choice, m) => run(choice, [m])}
              onDrag={(id) =>
                setDragged(id === null ? null : many && chosen.includes(id) ? targets : rows.filter((m) => m.id === id))
              }
              onContext={(id) => {
                if (!(many && chosen.includes(id))) selectRow(id, { add: false, range: false }, false);
                setMenuFor(id);
              }}
              menu={menu}
              density={layout.density}
              wide={paneOff}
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
              header={folderSelect}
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
                "relative isolate flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto",
                !openId && !writing && "max-md:hidden",
                paneOff && !openId && !writing && "md:hidden",
              )}
            >
              {writing ? (
                <Composer key={composing?.restored ? "restored" : "new"} mode="new" {...composer} />
              ) : many ? (
                <div className="m-auto space-y-3 p-6 text-center">
                  <div className="flex justify-center -space-x-2" aria-hidden>
                    {targets.slice(0, 5).map((m) => (
                      <span key={m.id} className="rounded-full bg-card ring-2 ring-card">
                        <Avatar name={sender(m)} address={m.from_address} className="size-12" />
                      </span>
                    ))}
                  </div>
                  <p className="text-lg font-semibold">{chosen.length} items selected</p>
                  <div className="flex flex-wrap justify-center gap-1">
                    <ActionButtons labels entries={entries} onAction={(choice) => run(choice, targets)} />
                  </div>
                  <Button variant="link" size="sm" onClick={clearSelection}>
                    Clear selection
                  </Button>
                </div>
              ) : openId ? (
                <ReadingPane
                  key={openId}
                  message={message}
                  thread={layout.conversations ? thread.data : undefined}
                  folderName={(id) => allFolders.find((f) => f.id === id)?.name ?? ""}
                  mailbox={readable.find((b) => b.id === message.data?.account_id)}
                  canChange={canChange}
                  composing={Boolean(answering)}
                  onCompose={(mode, id) => compose(mode, id)}
                  composer={
                    answering &&
                    opened && (
                      <Composer
                        key={composing?.restored ? "restored" : answering}
                        mode={answering}
                        message={opened}
                        {...composer}
                      />
                    )
                  }
                  entries={opened && canChange ? mailActions([opened], allFolders, readable) : []}
                  onAction={(choice) => opened && run(choice, [opened])}
                  onBack={close}
                  backOnDesktop={paneOff}
                />
              ) : (
                <div className="m-auto flex flex-col items-center gap-5 p-6 text-center text-sm text-muted-foreground">
                  <FairyMail className="w-52" />
                  <p>Choose a message to read it.</p>
                </div>
              )}
            </article>
          </div>
        </div>
        <StatusBar
          items={scheduledView ? (scheduled.data?.length ?? null) : list.total}
          unread={scheduledView ? null : unread}
          mailboxes={readable}
          checking={stillChecking}
          offline={mailboxes.stale || folders.stale || list.stale} // each refresh reloads these three
        />
      </div>
      <ShortcutsDialog open={help} onOpenChange={setHelp} />
      {signing && signatures.data && (
        <SignaturesDialog
          mailboxes={sendable}
          signatures={signatures.data}
          first={signing}
          onClose={() => setSigning(null)}
          onSaved={signatures.reload}
        />
      )}
      {toMove && (
        <MoveDialog
          count={toMove.length}
          mailbox={boxName(toMove[0].account_id)}
          folders={allFolders.filter((f) => f.account_id === toMove[0].account_id)}
          onMove={(id) => {
            setToMove(null);
            act("move", toMove, id);
          }}
          onClose={() => setToMove(null)}
        />
      )}
      {toDelete && (
        <DeleteForeverDialog
          count={toDelete.length}
          onDelete={() => {
            setToDelete(null);
            act("delete_forever", toDelete);
          }}
          onClose={() => setToDelete(null)}
        />
      )}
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
