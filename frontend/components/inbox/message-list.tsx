"use client";

import {
  ArrowDown,
  ArrowUp,
  Flag,
  Forward,
  Inbox,
  type LucideIcon,
  Mail,
  MailOpen,
  Paperclip,
  Reply,
  Trash2,
} from "lucide-react";
import {
  type CSSProperties,
  Fragment,
  type ReactNode,
  type Ref,
  useCallback,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
} from "react";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { ContextMenu, ContextMenuContent, ContextMenuTrigger } from "@/components/ui/context-menu";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, withQuery } from "@/lib/api";
import { AI_LABELS } from "@/lib/format";
import type { AiLabel, MailSummary, MessagePage } from "@/lib/types";
import { cn } from "@/lib/utils";

import { AiLabelBadge, Avatar, LABEL_COLORS, tint } from "./colors";
import { FairyMail } from "./fairy-mail";
import type { Density } from "./layout";
import type { ActionChoice } from "./mail-actions";

export type Sort = "date" | "from" | "subject" | "size" | "relevance";
export type Filter = "all" | "unread" | "flagged" | "attachments";
export type FlagChange = Partial<Pick<MailSummary, "seen" | "flagged" | "answered" | "forwarded">>;
type Query = Record<string, string | null>;

// [name, descending, ascending]
export const SORTS: Record<Sort, [string, string, string]> = {
  date: ["Date", "Newest on top", "Oldest on top"],
  from: ["From", "Z on top", "A on top"],
  subject: ["Subject", "Z on top", "A on top"],
  size: ["Size", "Largest on top", "Smallest on top"],
  relevance: ["Best match", "Best on top", "Worst on top"], // only for a search
};
const FILTERS: [Filter, string, LucideIcon][] = [
  ["all", "All", Inbox],
  ["unread", "Unread", Mail],
  ["flagged", "Flagged", Flag],
  ["attachments", "Has attachments", Paperclip],
];

async function pagesAfter(query: Query, page: MessagePage, count: number): Promise<MessagePage[]> {
  const pages: MessagePage[] = [];
  let cursor = page.next_cursor;
  while (cursor && pages.length < count) {
    const next = await api<MessagePage>(withQuery("/inbox/messages", { ...query, cursor }));
    pages.push(next);
    cursor = next.next_cursor;
  }
  return pages;
}

/**
 * The list, a page at a time. Page 1 comes through useApi (cached, and reloaded by polling);
 * when it reloads, the pages shown after it are fetched again from its new end, so no message
 * is skipped or shown twice as mail arrives or leaves. `patch` shows a change at once, and
 * `take` takes rows out at once for an action that moves them away.
 */
export function useMessageList(query: Query) {
  const first = useApi<MessagePage>("/inbox/messages", query);
  const key = withQuery("/inbox/messages", query);
  const [more, setMore] = useState<{ key: string; after: MessagePage; pages: MessagePage[] }>();
  const [loadingMore, setLoadingMore] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [changes, setChanges] = useState<{ base?: MessagePage; rows: Record<string, FlagChange> }>({ rows: {} });
  // Rows an action took out: null while it runs, then the page 1 shown when it ended. They stay
  // out until page 1 is fetched again after that, so no reload in between shows them again.
  const [taken, setTaken] = useState<Record<string, MessagePage | null>>({});
  const page1 = first.data;
  const shown = useRef(page1);
  useEffect(() => {
    shown.current = page1;
  }, [page1]);
  const extra = more?.key === key ? more : undefined;
  const fresh = !extra || extra.after === page1; // every page shown was fetched after page 1
  const last = extra?.pages.at(-1) ?? page1;
  const cursor = fresh ? (last?.next_cursor ?? null) : null;

  useEffect(() => {
    if (!page1 || fresh || !extra) return;
    let cancelled = false;
    pagesAfter(query, page1, extra.pages.length).then(
      (pages) => {
        if (!cancelled) setMore({ key, after: page1, pages });
      },
      () => undefined, // the older pages stay until the next reload
    );
    return () => {
      cancelled = true;
    };
  }, [page1, fresh, extra, key, query]);

  const loadMore = useCallback(
    (auto = false) => {
      if (!page1 || !cursor || loadingMore || (auto && failed === cursor)) return;
      const count = extra?.pages.length ?? 0;
      setLoadingMore(true);
      api<MessagePage>(withQuery("/inbox/messages", { ...query, cursor })).then(
        (page) => {
          setLoadingMore(false);
          setMore((m) => {
            const pages = m?.key === key && m.after === page1 ? m.pages : [];
            // Page 1 reloaded meanwhile: the pages after it are fetched again, without this one.
            return pages.length === count ? { key, after: page1, pages: [...pages, page] } : m;
          });
        },
        (err: unknown) => {
          setLoadingMore(false);
          setFailed(cursor);
          toast.error(err instanceof ApiError ? err.message : "Could not load more messages.");
        },
      );
    },
    [page1, cursor, loadingMore, failed, extra, key, query],
  );

  // A change shows until every page shown has been fetched again after it.
  const overlay = changes.base === page1 || !fresh ? changes.rows : {};
  const patch = useCallback(
    (id: string, change: FlagChange) =>
      setChanges((c) => {
        const rows = c.base === page1 || !fresh ? c.rows : {};
        return { base: page1, rows: { ...rows, [id]: { ...rows[id], ...change } } };
      }),
    [page1, fresh],
  );

  /** Take rows out of the list; call the returned function when the action has ended. */
  const take = useCallback((ids: string[]) => {
    setTaken((t) => ({ ...t, ...Object.fromEntries(ids.map((id) => [id, null])) }));
    return (done: boolean) => {
      const until = shown.current ?? null;
      setTaken((t) => {
        const next = { ...t };
        for (const id of ids) {
          if (done) next[id] = until;
          else delete next[id]; // it failed: they come back
        }
        return next;
      });
    };
  }, []);
  const out = (id: string) => id in taken && (taken[id] === null || taken[id] === page1 || !fresh);

  const ids = new Set<string>();
  const loaded = (page1 ? [page1, ...(extra?.pages ?? [])] : [])
    .flatMap((p) => p.items)
    .filter((m) => !ids.has(m.id) && Boolean(ids.add(m.id)));
  const rows = loaded.filter((m) => !out(m.id)).map((m) => (overlay[m.id] ? { ...m, ...overlay[m.id] } : m));

  return {
    rows,
    total: page1 ? page1.total - (loaded.length - rows.length) : null,
    error: first.error,
    stale: first.stale,
    loading: !page1 && !first.error,
    hasMore: Boolean(last?.next_cursor),
    loadingMore,
    loadMore,
    reload: first.reload,
    patch,
    take,
  };
}

export function sender(m: MailSummary): string {
  return m.from_name || m.from_address || "Unknown sender";
}

/** A conversation's row: who wrote it, first to last, by first name when there are several. */
function writers(m: MailSummary): string {
  if (m.participants.length < 2) return sender(m);
  return m.participants.map((p) => (p.name || p.address || "").split(/[\s@]/)[0]).join(", ");
}

function recipients(m: MailSummary): string {
  const names = m.to_preview.map((a) => a.name || a.address).filter(Boolean).join(", ");
  const more = m.to_count - m.to_preview.length;
  return `To: ${names || "(no recipients)"}${more > 0 ? ` +${more}` : ""}`;
}

// Mail shows the reader's local time, as mail apps do.
function listDate(iso: string): string {
  const date = new Date(iso);
  const now = new Date();
  if (date.toDateString() === now.toDateString()) {
    return date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  }
  return date.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: date.getFullYear() === now.getFullYear() ? undefined : "numeric",
  });
}

/** Outlook's headings: Today, Yesterday, this week's days, Last week, Earlier this month, Last month, Older. */
export function dateGroup(iso: string, now = new Date()): string {
  const date = new Date(iso);
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((midnight(now) - midnight(date)) / 86_400_000);
  const sinceMonday = (now.getDay() + 6) % 7;
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days <= sinceMonday) return date.toLocaleDateString("en-GB", { weekday: "long" });
  if (days <= sinceMonday + 7) return "Last week";
  const months = (now.getFullYear() - date.getFullYear()) * 12 + now.getMonth() - date.getMonth();
  if (months === 0) return "Earlier this month";
  return months === 1 ? "Last month" : "Older";
}

function SortMenu({
  sort,
  ascending,
  onSort,
  searching,
}: {
  sort: Sort;
  ascending: boolean;
  onSort: (sort: Sort, ascending: boolean) => void;
  searching: boolean;
}) {
  const [name, desc, asc] = SORTS[sort];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" aria-label={`Sort by ${name.toLowerCase()}, ${(ascending ? asc : desc).toLowerCase()}`}>
          {name}
          {ascending ? <ArrowUp aria-hidden /> : <ArrowDown aria-hidden />}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel>Sort by</DropdownMenuLabel>
        {/* Names start A to Z, as in Outlook; dates and sizes start with the newest and largest. */}
        <DropdownMenuRadioGroup value={sort} onValueChange={(v) => onSort(v as Sort, v === "from" || v === "subject")}>
          {(Object.keys(SORTS) as Sort[]).filter((s) => searching || s !== "relevance").map((s) => (
            <DropdownMenuRadioItem key={s} value={s}>
              {SORTS[s][0]}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuRadioGroup value={ascending ? "asc" : "desc"} onValueChange={(v) => onSort(sort, v === "asc")}>
          <DropdownMenuRadioItem value="desc">{desc}</DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="asc">{asc}</DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export type SelectHow = { add: boolean; range: boolean }; // Ctrl/Cmd+click, Shift+click

function Row({
  m,
  active,
  selected,
  selecting,
  tabbable,
  density,
  wide,
  toRecipients,
  showMailbox,
  canChange,
  onSelect,
  onAction,
  onDrag,
}: {
  m: MailSummary;
  active: boolean;
  selected: boolean;
  selecting: boolean; // several are selected, so every checkbox shows
  tabbable: boolean;
  density: Density;
  wide: boolean; // on one line, as in Gmail; phones keep the stacked row
  toRecipients: boolean;
  showMailbox: boolean;
  canChange: boolean;
  onSelect: (id: string, how: SelectHow) => void;
  onAction: (choice: ActionChoice, m: MailSummary) => void;
  onDrag: (id: string | null) => void;
}) {
  const subject = m.subject || "(no subject)";
  const to = toRecipients ? m.to_preview[0] : undefined;
  return (
    <li className="group relative mx-1.5 my-0.5">
      {/* The avatar gives way to the checkbox; a click beside the checkbox still opens the row. */}
      <span
        className={cn(
          "pointer-events-none absolute left-2.5 z-10 flex items-center justify-center",
          density === "compact" ? "top-2.5 size-7" : "top-3 size-9",
          wide && "md:top-1/2 md:size-7 md:-translate-y-1/2",
        )}
      >
        {canChange && (
          <input
            type="checkbox"
            aria-label={`Select ${subject}`}
            tabIndex={-1}
            checked={selected}
            onChange={() => onSelect(m.id, { add: true, range: false })}
            className={cn(
              "peer pointer-events-auto absolute z-10 size-4 accent-primary max-md:hidden",
              !selecting && "opacity-0 group-hover:opacity-100 focus:opacity-100",
            )}
          />
        )}
        <Avatar
          name={to ? to.name || to.address || "?" : sender(m)}
          address={to ? to.address : m.from_address}
          className={cn(
            "size-full text-xs transition-opacity",
            canChange && "md:group-hover:opacity-0 md:peer-focus:opacity-0",
            selecting && "md:opacity-0",
          )}
        />
      </span>
      <button
        type="button"
        data-row
        data-id={m.id}
        tabIndex={tabbable ? 0 : -1}
        onClick={(e) => onSelect(m.id, { add: e.ctrlKey || e.metaKey, range: e.shiftKey })}
        draggable={canChange}
        onDragStart={(e) => {
          e.dataTransfer.setData("text/plain", subject); // Firefox drags nothing without data
          e.dataTransfer.effectAllowed = "move";
          onDrag(m.id);
        }}
        onDragEnd={() => onDrag(null)}
        aria-current={active ? "true" : undefined}
        className={cn(
          "block w-full space-y-0.5 rounded-xl pr-3 text-left transition-colors outline-none select-none hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
          density === "compact" ? "py-1.5 pl-12" : "py-2.5 pl-14",
          // The lines below dissolve into this one, and `order` puts their parts in Gmail's order.
          wide && "md:flex md:items-center md:gap-3 md:space-y-0 md:pl-12",
          !m.seen && "bg-primary/5",
          selected && "bg-accent shadow-sm ring-1 ring-primary/30 ring-inset hover:bg-accent",
        )}
      >
        <span className={cn("flex items-center gap-2 text-sm", wide && "md:contents")}>
          <span className={cn("flex min-w-0 flex-1 items-center gap-2", wide && "md:w-44 md:flex-none")}>
            {!m.seen && <span aria-hidden className="size-2 shrink-0 rounded-full bg-primary" />}
            <span className={cn("min-w-0 flex-1 truncate", !m.seen && "font-semibold")}>
              {!m.seen && <span className="sr-only">Unread: </span>}
              {toRecipients ? recipients(m) : writers(m)}
            </span>
            {m.thread_count > 1 && (
              <span className="shrink-0 text-xs text-muted-foreground">
                ({m.thread_count})<span className="sr-only"> messages</span>
              </span>
            )}
          </span>
          {showMailbox && (
            <span className={cn("max-w-28 shrink-0 truncate text-xs text-muted-foreground", wide && "md:w-20")}>
              {m.mailbox}
            </span>
          )}
          <time
            className={cn(
              "shrink-0 text-xs text-muted-foreground",
              !m.seen && "font-medium text-primary",
              wide && "md:order-3 md:w-20 md:text-right",
            )}
            dateTime={m.received_at}
          >
            {listDate(m.received_at)}
          </time>
        </span>
        <span className={cn("flex items-center gap-1.5 text-sm", wide && "md:contents")}>
          <span
            className={cn(
              "min-w-0 flex-1 truncate",
              wide && "md:order-1 md:flex-initial",
              !m.seen && "font-semibold text-primary",
            )}
          >
            {subject}
          </span>
          {m.ai_label && <AiLabelBadge label={m.ai_label} />}
          <span className={cn("flex shrink-0 items-center gap-1.5 empty:hidden", wide && "md:order-2")}>
            {m.answered && <Reply role="img" aria-label="Replied" className="size-3.5 shrink-0 text-muted-foreground" />}
            {m.forwarded && (
              <Forward role="img" aria-label="Forwarded" className="size-3.5 shrink-0 text-muted-foreground" />
            )}
            {m.has_attachments && (
              <Paperclip role="img" aria-label="Has attachments" className="size-3.5 shrink-0 text-muted-foreground" />
            )}
            {m.flagged && (
              <Flag role="img" aria-label="Flagged" className="size-3.5 shrink-0 fill-current text-status-critical" />
            )}
          </span>
        </span>
        {(wide || density === "comfortable") && (
          <span
            className={cn(
              "block truncate text-xs text-muted-foreground",
              wide && "md:order-1 md:min-w-0 md:flex-1",
              density === "compact" && "max-md:hidden",
            )}
          >
            {m.snippet || " "}
          </span>
        )}
      </button>
      {canChange && (
        // Mouse shortcuts; the keyboard has Delete, Ctrl+Q, Ctrl+U and Insert.
        <span
          className={cn(
            "absolute top-1.5 right-2 hidden items-center gap-0.5 rounded-full border bg-card px-1 shadow-sm group-hover:flex",
            wide && "md:top-1/2 md:-translate-y-1/2",
          )}
        >
          <Button
            variant="ghost"
            size="icon-xs"
            tabIndex={-1}
            aria-label="Delete"
            title="Delete"
            onClick={() => onAction("delete", m)}
          >
            <Trash2 />
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            tabIndex={-1}
            aria-label={m.seen ? "Mark unread" : "Mark read"}
            title={m.seen ? "Mark unread" : "Mark read"}
            onClick={() => onAction(m.seen ? "unread" : "read", m)}
          >
            {m.seen ? <Mail /> : <MailOpen />}
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            tabIndex={-1}
            aria-label={m.flagged ? "Unflag" : "Flag"}
            title={m.flagged ? "Unflag" : "Flag"}
            onClick={() => onAction(m.flagged ? "unflag" : "flag", m)}
          >
            <Flag className={cn(m.flagged && "fill-current text-status-critical")} />
          </Button>
        </span>
      )}
    </li>
  );
}

export function MessageList({
  title,
  list,
  viewKey,
  activeId,
  chosen,
  onSelect,
  canChange,
  onAction,
  onDrag,
  onContext,
  menu,
  density,
  wide,
  sort,
  ascending,
  onSort,
  filter,
  onFilter,
  label,
  onLabel,
  toRecipients,
  showMailbox,
  searching,
  header,
  listRef,
  className,
  style,
}: {
  title: string;
  list: ReturnType<typeof useMessageList>;
  viewKey: string; // the list scrolls back to the top when this changes
  activeId: string | null;
  chosen: string[]; // the messages selected, when there are several
  onSelect: (id: string, how: SelectHow) => void;
  canChange: boolean;
  onAction: (choice: ActionChoice, m: MailSummary) => void;
  onDrag: (id: string | null) => void;
  onContext: (id: string) => void; // a row was right-clicked, or Shift+F10 pressed on it
  menu: ReactNode; // the right-click menu's items
  density: Density;
  wide: boolean; // no reading pane beside it: each message on one line
  sort: Sort;
  ascending: boolean;
  onSort: (sort: Sort, ascending: boolean) => void;
  filter: Filter;
  onFilter: (filter: Filter) => void;
  label: AiLabel | null;
  onLabel: (label: AiLabel | null) => void;
  toRecipients: (m: MailSummary) => boolean; // Sent and Drafts show who the mail is to
  showMailbox: boolean;
  searching: boolean;
  header?: ReactNode;
  listRef: Ref<HTMLUListElement>;
  className?: string;
  style?: CSSProperties;
}) {
  const { rows, hasMore, loadingMore, loadMore } = list;
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = 0;
  }, [viewKey]);

  // The chosen tab may be out of view, when the page opens on it.
  const tabs = useRef<HTMLDivElement>(null);
  useEffect(() => {
    tabs.current?.querySelector("[aria-pressed=true]")?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [label]);

  // The next page loads as the end of the list comes into view.
  const [end, setEnd] = useState<HTMLButtonElement | null>(null);
  const autoLoad = useEffectEvent(() => loadMore(true));
  useEffect(() => {
    if (!end || typeof IntersectionObserver === "undefined") return; // tests press "Load more"
    const observer = new IntersectionObserver((entries) => entries[0]?.isIntersecting && autoLoad(), {
      rootMargin: "400px 0px",
    });
    observer.observe(end);
    return () => observer.disconnect();
  }, [end, rows.length, loadingMore]); // observing again checks whether the end is still in view

  const tabbable = rows.some((m) => m.id === activeId) ? activeId : rows[0]?.id;
  return (
    <section aria-label="Message list" className={cn("flex min-h-0 min-w-0 flex-col", className)} style={style}>
      <div className="space-y-2 border-b p-3">
        {header}
        <div className="flex items-center gap-2">
          <h2 className="min-w-0 flex-1 truncate text-lg font-semibold tracking-tight">{title}</h2>
          <SortMenu sort={sort} ascending={ascending} onSort={onSort} searching={searching} />
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <div role="group" aria-label="Show" className="flex flex-wrap gap-1">
            {FILTERS.map(([value, text, Icon]) => (
              <Button
                key={value}
                size="xs"
                className="rounded-full"
                variant={filter === value ? "default" : "ghost"}
                aria-pressed={filter === value}
                onClick={() => onFilter(value)}
              >
                <Icon className="max-sm:hidden" aria-hidden />
                {text}
              </Button>
            ))}
          </div>
        </div>
      </div>
      {/* Only once replies have AI labels (AI is on for the organization). */}
      {(label || rows.some((m) => m.ai_label)) && (
        <div
          ref={tabs}
          role="group"
          aria-label="AI label"
          className="flex shrink-0 overflow-x-auto border-b px-1 [scrollbar-width:thin]"
        >
          {[null, ...(Object.keys(AI_LABELS) as AiLabel[])].map((key) => {
            const color = key ? LABEL_COLORS[key] : "var(--primary)";
            return (
              <button
                key={key ?? "all"}
                type="button"
                aria-pressed={label === key}
                onClick={() => onLabel(key)}
                className={cn(
                  "flex shrink-0 items-center gap-1.5 rounded-t-lg border-b-2 border-transparent px-2.5 py-2 text-xs whitespace-nowrap text-muted-foreground outline-none hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                  label === key && "font-medium text-foreground",
                )}
                style={label === key ? { borderColor: color, background: tint(color, 12) } : undefined}
              >
                {key && <span aria-hidden className="size-2 rounded-full" style={{ background: color }} />}
                {key ? AI_LABELS[key] : "All labels"}
              </button>
            );
          })}
        </div>
      )}
      <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
        {list.error ? (
          <ErrorState error={list.error} onRetry={list.reload} />
        ) : list.loading ? (
          <LoadingState />
        ) : rows.length === 0 ? (
          <div className="flex flex-col items-center gap-3 px-6 py-10 text-center text-sm text-muted-foreground">
            <FairyMail className="w-32" />
            <p>{searching || filter !== "all" || label ? "No messages match." : "No messages here."}</p>
          </div>
        ) : (
          <>
            <ContextMenu>
              <ContextMenuTrigger asChild disabled={!canChange}>
                <ul
                  aria-label="Messages"
                  ref={listRef}
                  onContextMenu={
                    canChange
                      ? (e) => {
                          const row = (e.target as Element).closest("li")?.querySelector<HTMLElement>("[data-id]");
                          if (row?.dataset.id) onContext(row.dataset.id);
                          else e.preventDefault(); // a date heading: no menu
                        }
                      : undefined
                  }
                >
                  {rows.map((m, i) => {
                    const group = sort === "date" ? dateGroup(m.received_at) : null;
                    return (
                      <Fragment key={m.id}>
                        {group && (i === 0 || dateGroup(rows[i - 1].received_at) !== group) && (
                          <li className="sticky top-0 z-20 bg-card/90 px-3 py-1.5 backdrop-blur-sm">
                            <h3 className="w-fit rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-semibold text-accent-foreground">
                              {group}
                            </h3>
                          </li>
                        )}
                        <Row
                          m={m}
                          active={chosen.length === 0 && m.id === activeId}
                          selected={chosen.length > 0 ? chosen.includes(m.id) : m.id === activeId}
                          selecting={chosen.length > 0}
                          tabbable={m.id === tabbable}
                          density={density}
                          wide={wide}
                          toRecipients={toRecipients(m)}
                          showMailbox={showMailbox}
                          canChange={canChange}
                          onSelect={onSelect}
                          onAction={onAction}
                          onDrag={onDrag}
                        />
                      </Fragment>
                    );
                  })}
                </ul>
              </ContextMenuTrigger>
              <ContextMenuContent>{menu}</ContextMenuContent>
            </ContextMenu>
            {hasMore && (
              <div className="p-2 text-center">
                <Button ref={setEnd} variant="ghost" size="sm" disabled={loadingMore} onClick={() => loadMore()}>
                  {loadingMore ? "Loading…" : "Load more"}
                </Button>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
