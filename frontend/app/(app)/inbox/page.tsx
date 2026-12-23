"use client";

import { ArrowLeft, Download, Paperclip, Reply, ReplyAll, Send, Sparkles, Star } from "lucide-react";
import Link from "next/link";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { Pagination } from "@/components/common";
import { useFilters } from "@/components/filter-bar";
import { hasRemoteImages, MailBody } from "@/components/mail-body";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useApi, usePolling } from "@/hooks/use-api";
import { api, API_BASE, ApiError } from "@/lib/api";
import { AI_LABELS, formatBytes } from "@/lib/format";
import { can } from "@/lib/permissions";
import type {
  AiLabel,
  MailAddress,
  MailAttachment,
  MailFolder,
  Mailbox,
  MailMessage,
  MailRecipients,
  MailSummary,
  Page,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const POLL_MS = 60_000; // the server copies new mail every minute
const ALL = "all"; // folder picker value for every Inbox together
const PAGE_SIZE = 50;

function sender(m: MailSummary): string {
  return m.from_name || m.from_address || "Unknown sender";
}

function addresses(list: MailAddress[]): string {
  return list.map((a) => (a.name && a.address ? `${a.name} <${a.address}>` : a.address || a.name)).join(", ");
}

// Mail shows the reader's local time, as mail apps do.
function listDate(iso: string): string {
  const date = new Date(iso);
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })
    : date.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

function fullDate(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

function AttachmentButton({ messageId, attachment }: { messageId: string; attachment: MailAttachment }) {
  const [busy, setBusy] = useState(false);

  async function download() {
    setBusy(true);
    try {
      // Fetched rather than linked, so an error is shown instead of saved as a file.
      const response = await fetch(`${API_BASE}/inbox/messages/${messageId}/attachments/${attachment.part}`);
      if (!response.ok) {
        const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
        toast.error(typeof body?.detail === "string" ? body.detail : "Could not download the attachment.");
        return;
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = attachment.filename ?? "attachment";
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000); // some browsers read it after click()
    } catch {
      toast.error("Cannot reach the server. Check your connection.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button variant="outline" size="sm" disabled={busy} onClick={() => void download()}>
      <Download aria-hidden />
      {attachment.filename ?? "Attachment"}
      {attachment.size !== null && <span className="text-muted-foreground">{formatBytes(attachment.size)}</span>}
    </Button>
  );
}

function FolderButton({
  label,
  count,
  active,
  onClick,
}: {
  label: string;
  count: number;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "true" : undefined}
      className={cn(
        "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-accent",
        active && "bg-accent font-medium",
      )}
    >
      <span className="flex-1 truncate">{label}</span>
      {count > 0 && (
        <span className="text-xs text-muted-foreground">
          {count}
          <span className="sr-only"> unread</span>
        </span>
      )}
    </button>
  );
}

function count(r: MailRecipients): number {
  return r.to.length + r.cc.length;
}

function ReplyForm({
  message,
  replyAll,
  onSent,
  onCancel,
}: {
  message: MailMessage;
  replyAll: boolean;
  onSent: () => void;
  onCancel: () => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const recipients = replyAll ? message.reply_all_recipients : message.reply_recipients;

  async function send(event: FormEvent) {
    event.preventDefault();
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      const { refused } = await api<{ refused: string[] }>(`/inbox/messages/${message.id}/reply`, {
        method: "POST",
        body: { body: text, reply_all: replyAll },
      });
      if (refused.length > 0) toast.warning(`Reply sent, but the mail server refused ${refused.join(", ")}.`);
      else toast.success("Reply sent.");
      onSent();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not send the reply.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={send} aria-label={replyAll ? "Reply all" : "Reply"} className="space-y-2 border-b p-4">
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-sm">
        <dt className="text-muted-foreground">To</dt>
        <dd className="break-all">{addresses(recipients.to)}</dd>
        {recipients.cc.length > 0 && (
          <>
            <dt className="text-muted-foreground">Cc</dt>
            <dd className="break-all">{addresses(recipients.cc)}</dd>
          </>
        )}
      </dl>
      <Textarea
        aria-label="Your reply"
        value={text}
        onChange={(e) => setText(e.target.value)}
        maxLength={100_000}
        rows={6}
        autoFocus
      />
      <p className="text-xs text-muted-foreground">
        Sent from {message.mailbox} as plain text, with the message below quoted under your reply.
      </p>
      <div className="flex gap-2">
        <Button type="submit" disabled={busy || !text.trim()}>
          <Send aria-hidden />
          {busy ? "Sending…" : "Send"}
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function MessageView({
  id,
  mailboxes,
  canChange,
  onChanged,
  onBack,
}: {
  id: string;
  mailboxes: Mailbox[];
  canChange: boolean;
  onChanged: () => void;
  onBack: () => void;
}) {
  const message = useApi<MailMessage>(`/inbox/messages/${id}`);
  const [showImages, setShowImages] = useState(false);
  const [replying, setReplying] = useState<"reply" | "all" | null>(null);
  const opened = useRef(false);
  const m = message.data;
  const reload = message.reload;

  useEffect(() => {
    // Opening a message marks it read, in the mailbox too (best effort). Only on opening,
    // so "Mark unread" sticks.
    if (!m || opened.current) return;
    opened.current = true;
    if (m.seen || !canChange) return;
    api(`/inbox/messages/${m.id}`, { method: "PATCH", body: { seen: true } })
      .then(() => {
        reload();
        onChanged();
      })
      .catch(() => undefined);
  }, [m, canChange, reload, onChanged]);

  async function change(body: { seen?: boolean; flagged?: boolean }) {
    try {
      await api(`/inbox/messages/${id}`, { method: "PATCH", body });
      reload();
      onChanged();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not change the message.");
    }
  }

  if (message.error) return <ErrorState error={message.error} onRetry={reload} />;
  if (!m) return <LoadingState rows={4} label="Loading the message" />;
  const box = mailboxes.find((b) => b.id === m.account_id);
  const cantSend = !box || (box.provider === "imap" && !box.smtp_host) // Google sends over its API
    ? "was connected without an SMTP server, so it can only read mail"
    : box.status === "auth_failed"
      ? "can't sign in, so it can't send replies until it's reconnected"
      : null;
  return (
    <>
      <div className="space-y-3 border-b p-4">
        <div className="flex flex-wrap items-start gap-2">
          <Button variant="ghost" size="icon-sm" className="md:hidden" onClick={onBack} aria-label="Back to the list">
            <ArrowLeft />
          </Button>
          <h2 className="min-w-0 flex-1 text-lg font-semibold break-words">{m.subject || "(no subject)"}</h2>
          {canChange && (
            <div className="flex gap-1">
              <Button variant="ghost" size="sm" onClick={() => void change({ seen: !m.seen })}>
                {m.seen ? "Mark unread" : "Mark read"}
              </Button>
              <Button variant="ghost" size="sm" aria-pressed={m.flagged} onClick={() => void change({ flagged: !m.flagged })}>
                <Star className={cn(m.flagged && "fill-current text-status-warning")} aria-hidden />
                {m.flagged ? "Unflag" : "Flag"}
              </Button>
            </div>
          )}
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-sm">
          <dt className="text-muted-foreground">From</dt>
          <dd className="break-all">{addresses([{ name: m.from_name, address: m.from_address }]) || "–"}</dd>
          <dt className="text-muted-foreground">To</dt>
          <dd className="break-all">{addresses(m.to) || "–"}</dd>
          {m.cc.length > 0 && (
            <>
              <dt className="text-muted-foreground">Cc</dt>
              <dd className="break-all">{addresses(m.cc)}</dd>
            </>
          )}
          <dt className="text-muted-foreground">Date</dt>
          <dd>{fullDate(m.sent_at ?? m.received_at)}</dd>
          <dt className="text-muted-foreground">Mailbox</dt>
          <dd>
            {m.mailbox} · {m.folder}
          </dd>
        </dl>
        {m.ai_summary && m.ai_label && (
          <section aria-label="AI summary" className="space-y-1 rounded-md border bg-muted/50 p-3 text-sm">
            <p className="flex items-center gap-2 text-xs text-muted-foreground">
              <Sparkles className="size-3.5" aria-hidden />
              AI summary, may be inaccurate
              <Badge variant="secondary">{AI_LABELS[m.ai_label]}</Badge>
            </p>
            <p>{m.ai_summary}</p>
          </section>
        )}
        {m.ai_status === "over_quota" && (
          <p className="text-xs text-muted-foreground">
            No AI summary: this month&apos;s summaries were used up when this reply arrived.
          </p>
        )}
        {m.attachments.length > 0 && (
          <ul aria-label="Attachments" className="flex flex-wrap gap-2">
            {m.attachments.map((a) => (
              <li key={a.part}>
                <AttachmentButton messageId={m.id} attachment={a} />
              </li>
            ))}
          </ul>
        )}
        {canChange &&
          !replying &&
          (cantSend ? (
            <p className="text-xs text-muted-foreground">
              {m.mailbox} {cantSend}.
            </p>
          ) : (
            <div className="flex gap-2">
              {count(m.reply_recipients) > 0 && (
                <Button variant="outline" size="sm" onClick={() => setReplying("reply")}>
                  <Reply aria-hidden />
                  Reply
                </Button>
              )}
              {count(m.reply_all_recipients) > count(m.reply_recipients) && (
                <Button variant="outline" size="sm" onClick={() => setReplying("all")}>
                  <ReplyAll aria-hidden />
                  Reply all
                </Button>
              )}
            </div>
          ))}
      </div>
      {replying && (
        <ReplyForm
          message={m}
          replyAll={replying === "all"}
          onSent={() => {
            setReplying(null);
            reload();
            onChanged();
          }}
          onCancel={() => setReplying(null)}
        />
      )}
      <div className="flex min-h-0 flex-1 flex-col gap-2 p-4">
        {m.body_html ? (
          <>
            {!showImages && hasRemoteImages(m.body_html) && (
              <div className="flex items-center gap-2 rounded-md border bg-muted/40 px-3 py-2 text-xs">
                <span className="flex-1">Images from the web are hidden, so the sender can&apos;t tell you opened it.</span>
                <Button variant="outline" size="sm" onClick={() => setShowImages(true)}>
                  Show images
                </Button>
              </div>
            )}
            <MailBody html={m.body_html} showImages={showImages} />
          </>
        ) : (
          <p className="text-sm break-words whitespace-pre-wrap">{m.body_text || "This message has no text."}</p>
        )}
      </div>
    </>
  );
}

function InboxPage() {
  const { currentOrg, me, setMe } = useAuth();
  const { params, update, page, setPage } = useFilters();
  const folderId = params.get("folder");
  const q = params.get("q") ?? "";
  const unread = params.get("unread") === "1";
  const flagged = params.get("flagged") === "1";
  const labelParam = params.get("label") ?? "";
  const label = Object.hasOwn(AI_LABELS, labelParam) ? (labelParam as AiLabel) : null;
  const selected = params.get("message");
  const canChange = can.replyInInbox(currentOrg?.role);

  const mailboxes = useApi<Mailbox[]>("/inbox/accounts");
  const folders = useApi<MailFolder[]>("/inbox/folders");
  const messages = useApi<Page<MailSummary>>("/inbox/messages", {
    folder_id: folderId,
    q: q || null,
    unread: unread || null,
    flagged: flagged || null,
    label,
    page: page > 1 ? page : null,
  });
  const reloadFolders = folders.reload;
  const reloadMessages = messages.reload;
  const reloadAll = useCallback(() => {
    reloadFolders();
    reloadMessages();
  }, [reloadFolders, reloadMessages]);
  usePolling(true, reloadAll, POLL_MS);

  // The navigation's unread badge follows the counts shown here, without asking the server again.
  const inboxUnread = (folders.data ?? []).filter((f) => f.role === "inbox").reduce((n, f) => n + f.unread, 0);
  useEffect(() => {
    if (folders.data && me && me.inbox_unread !== inboxUnread) setMe({ ...me, inbox_unread: inboxUnread });
  }, [folders.data, inboxUnread, me, setMe]);

  const readable = (mailboxes.data ?? []).filter((m) => m.has_access);
  const signedOut = readable.filter((m) => m.status === "auth_failed");
  const view = (changes: Record<string, string | null>) => update({ page: null, message: null, ...changes });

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

  const folderOptions = readable.flatMap((box) =>
    (folders.data ?? [])
      .filter((f) => f.account_id === box.id)
      .map((f) => ({ ...f, label: `${box.display_name ?? box.email_address} · ${f.name}` })),
  );
  const items = messages.data?.items ?? [];

  return (
    <>
      {header}
      {signedOut.length > 0 && (
        <Alert>
          <AlertDescription>
            {signedOut.map((m) => m.email_address).join(", ")} can&apos;t sign in, so new mail isn&apos;t arriving.
            Reconnect {signedOut.length === 1 ? "it" : "them"} on the Mailboxes page.
          </AlertDescription>
        </Alert>
      )}
      <div className="grid grid-cols-1 overflow-hidden rounded-xl border bg-card shadow-xs md:h-[calc(100dvh-13rem)] md:min-h-[32rem] md:grid-cols-[13rem_20rem_minmax(0,1fr)]">
        <nav aria-label="Folders" className="hidden space-y-3 overflow-y-auto border-r p-2 text-sm md:block">
          <FolderButton label="All inboxes" count={inboxUnread} active={!folderId} onClick={() => view({ folder: null })} />
          {readable.map((box) => (
            <div key={box.id} role="group" aria-labelledby={`mailbox-${box.id}`}>
              <p id={`mailbox-${box.id}`} className="truncate px-2 pb-1 text-xs font-semibold text-muted-foreground">
                {box.display_name ?? box.email_address}
              </p>
              {folderOptions
                .filter((f) => f.account_id === box.id)
                .map((f) => (
                  <FolderButton
                    key={f.id}
                    label={f.name}
                    count={f.unread}
                    active={folderId === f.id}
                    onClick={() => view({ folder: f.id })}
                  />
                ))}
            </div>
          ))}
        </nav>
        <section aria-label="Message list" className={cn("flex min-h-0 flex-col md:border-r", selected && "max-md:hidden")}>
          <div className="space-y-2 border-b p-3">
            <div className="md:hidden">
              <Select value={folderId ?? ALL} onValueChange={(v) => view({ folder: v === ALL ? null : v })}>
                <SelectTrigger aria-label="Folder" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>All inboxes</SelectItem>
                  {folderOptions.map((f) => (
                    <SelectItem key={f.id} value={f.id}>
                      {f.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <form
              role="search"
              onSubmit={(event) => {
                event.preventDefault();
                const text = String(new FormData(event.currentTarget).get("q") ?? "").trim();
                view({ q: text || null });
              }}
            >
              <Input name="q" type="search" defaultValue={q} placeholder="Search mail, then press Enter" aria-label="Search mail" />
            </form>
            <div className="flex gap-1">
              <Button size="sm" variant={unread ? "secondary" : "ghost"} aria-pressed={unread} onClick={() => view({ unread: unread ? null : "1" })}>
                Unread
              </Button>
              <Button size="sm" variant={flagged ? "secondary" : "ghost"} aria-pressed={flagged} onClick={() => view({ flagged: flagged ? null : "1" })}>
                Flagged
              </Button>
              {/* Only once replies have AI labels (AI is on for the organization). */}
              {(label || items.some((m) => m.ai_label)) && (
                <Select value={label ?? ALL} onValueChange={(v) => view({ label: v === ALL ? null : v })}>
                  <SelectTrigger size="sm" aria-label="AI label" className="ml-auto w-40">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ALL}>All labels</SelectItem>
                    {(Object.keys(AI_LABELS) as AiLabel[]).map((key) => (
                      <SelectItem key={key} value={key}>
                        {AI_LABELS[key]}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </div>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {messages.error ? (
              <ErrorState error={messages.error} onRetry={messages.reload} />
            ) : !messages.data ? (
              <LoadingState />
            ) : items.length === 0 ? (
              <p className="p-6 text-center text-sm text-muted-foreground">
                {q || unread || flagged || label ? "No messages match." : "No messages here."}
              </p>
            ) : (
              <ul aria-label="Messages" className="divide-y">
                {items.map((m) => (
                  <li key={m.id}>
                    <button
                      type="button"
                      onClick={() => update({ message: m.id })}
                      aria-current={selected === m.id ? "true" : undefined}
                      className={cn("w-full space-y-0.5 px-3 py-2.5 text-left hover:bg-accent", selected === m.id && "bg-accent")}
                    >
                      <span className="flex items-center gap-2 text-sm">
                        {!m.seen && <span className="size-2 shrink-0 rounded-full bg-primary" aria-hidden />}
                        <span className={cn("min-w-0 flex-1 truncate", !m.seen && "font-semibold")}>
                          {!m.seen && <span className="sr-only">Unread: </span>}
                          {sender(m)}
                        </span>
                        {m.flagged && (
                          <Star
                            role="img"
                            aria-label="Flagged"
                            className="size-3.5 shrink-0 fill-current text-status-warning"
                          />
                        )}
                        {m.answered && <Reply role="img" aria-label="Replied" className="size-3.5 shrink-0" />}
                        {m.has_attachments && (
                          <Paperclip role="img" aria-label="Has attachments" className="size-3.5 shrink-0" />
                        )}
                        <time className="shrink-0 text-xs text-muted-foreground" dateTime={m.received_at}>
                          {listDate(m.received_at)}
                        </time>
                      </span>
                      <span className="flex items-center gap-1.5">
                        <span className={cn("min-w-0 flex-1 truncate text-sm", !m.seen && "font-semibold")}>
                          {m.subject || "(no subject)"}
                        </span>
                        {m.ai_label && (
                          <Badge variant="secondary" className="shrink-0">
                            {AI_LABELS[m.ai_label]}
                          </Badge>
                        )}
                      </span>
                      <span className="block truncate text-xs text-muted-foreground">
                        {!folderId && readable.length > 1 && `${m.mailbox} · `}
                        {m.snippet}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {messages.data && messages.data.total > PAGE_SIZE && (
            <div className="border-t px-3 pb-2">
              <Pagination page={page} pageSize={PAGE_SIZE} total={messages.data.total} onPage={setPage} />
            </div>
          )}
        </section>
        <article aria-label="Message" className={cn("flex min-h-0 flex-col overflow-y-auto", !selected && "max-md:hidden")}>
          {selected ? (
            <MessageView
              key={selected}
              id={selected}
              mailboxes={readable}
              canChange={canChange}
              onChanged={reloadAll}
              onBack={() => update({ message: null })}
            />
          ) : (
            <p className="m-auto p-6 text-sm text-muted-foreground">Choose a message to read it.</p>
          )}
        </article>
      </div>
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
