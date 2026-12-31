"use client";

import {
  ArrowLeft,
  ChevronUp,
  Download,
  File,
  FileArchive,
  FileSpreadsheet,
  FileText,
  Forward,
  ImageIcon,
  type LucideIcon,
  MoreHorizontal,
  Reply,
  ReplyAll,
  Sparkles,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { toast } from "sonner";

import { hasRemoteImages, MailBody } from "@/components/mail-body";
import { ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { type ApiState, useApi } from "@/hooks/use-api";
import { API_BASE } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import type { MailAddress, MailAttachment, Mailbox, MailMessage, MailRecipients, MailSummary } from "@/lib/types";
import { cn } from "@/lib/utils";

import { AiLabelBadge, Avatar, senderColor, tint } from "./colors";
import type { ComposeMode } from "./composer";
import type { ActionChoice, ActionEntry } from "./mail-actions";

const SHOWN_RECIPIENTS = 3;

export function fullDate(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

function count(r: MailRecipients): number {
  return r.to.length + r.cc.length;
}

export const mailboxName = (box: Mailbox) =>
  box.display_name ? `${box.display_name} <${box.email_address}>` : box.email_address;

/** Why a mailbox can't send, or null when it can. */
export function cantSendFrom(box: Mailbox | undefined): string | null {
  return !box || (box.provider === "imap" && !box.smtp_host) // Google and Microsoft send over their APIs
    ? "was connected without an SMTP server, so it can only read mail"
    : box.status === "auth_failed"
      ? "can't sign in, so it can't send mail until it's reconnected"
      : null;
}

/** The replies and forward `m` offers, or why its mailbox can't send any. */
export function replyOptions(m: MailMessage, box: Mailbox | undefined) {
  const cantSend = cantSendFrom(box);
  return {
    cantSend,
    reply: !cantSend && count(m.reply_recipients) > 0,
    all: !cantSend && count(m.reply_all_recipients) > count(m.reply_recipients),
    forward: !cantSend,
  };
}

function Recipients({ label, list }: { label: string; list: MailAddress[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? list : list.slice(0, SHOWN_RECIPIENTS);
  return (
    <p className="text-muted-foreground">
      {label}:{" "}
      {shown.map((a, i) => (
        <span key={i} title={a.address ?? undefined} className="text-foreground">
          {i > 0 && "; "}
          {a.name || a.address}
        </span>
      ))}
      {list.length > shown.length && (
        <button
          type="button"
          className="ml-1.5 text-primary hover:underline"
          aria-label={`Show ${list.length - shown.length} more`}
          onClick={() => setAll(true)}
        >
          +{list.length - shown.length}
        </button>
      )}
    </p>
  );
}

/** An attachment's icon and colour, by its content type. */
function fileLook(type: string): [LucideIcon, string] {
  if (type.startsWith("image/")) return [ImageIcon, "var(--metric-pink)"];
  if (/sheet|excel|csv/.test(type)) return [FileSpreadsheet, "var(--metric-teal)"];
  if (type.includes("pdf")) return [FileText, "var(--status-critical)"];
  if (/word|^text\//.test(type)) return [FileText, "var(--metric-blue)"];
  if (/zip|compressed|x-tar/.test(type)) return [FileArchive, "var(--status-warning)"];
  return [File, "var(--series-pass)"];
}

function AttachmentButton({ messageId, attachment }: { messageId: string; attachment: MailAttachment }) {
  const [busy, setBusy] = useState(false);
  const [Icon, color] = fileLook(attachment.content_type);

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
    <Button
      variant="outline"
      className="h-auto max-w-full gap-2.5 rounded-xl bg-card p-2 pr-3 text-left"
      disabled={busy}
      onClick={() => void download()}
    >
      <span
        aria-hidden
        className="flex size-9 shrink-0 items-center justify-center rounded-lg"
        style={{ background: tint(color), color }}
      >
        <Icon className="size-4.5" />
      </span>
      <span className="min-w-0">
        <span className="block max-w-52 truncate" title={attachment.filename ?? undefined}>
          {attachment.filename ?? "Attachment"}
        </span>{" "}
        {attachment.size !== null && (
          <span className="block text-xs font-normal text-muted-foreground">{formatBytes(attachment.size)}</span>
        )}
      </span>
      <Download className="text-muted-foreground" aria-hidden />
    </Button>
  );
}

type Compose = Exclude<ComposeMode, "new">;

const senderOf = (m: MailSummary) => m.from_name || m.from_address || "Unknown sender";

/** One message in full: who wrote it and to whom, what can be done with it, and its text. */
function MessageView({
  m,
  mailbox,
  canChange,
  composing,
  onCompose,
  entries,
  onAction,
  onCollapse,
  alone = false,
}: {
  m: MailMessage;
  mailbox: Mailbox | undefined;
  canChange: boolean;
  composing: boolean; // a reply or forward of it is open
  onCompose: (mode: Compose) => void;
  entries: ActionEntry[];
  onAction: (choice: ActionChoice) => void;
  onCollapse?: () => void; // another message of the conversation, opened in place
  alone?: boolean; // the only one shown: its text fills the pane
}) {
  const [showImages, setShowImages] = useState(false);
  const { cantSend, reply, all, forward } = replyOptions(m, mailbox);
  const from = senderOf(m);
  return (
    <section aria-label={`Message from ${from}`} className={cn("flex flex-col", alone && "min-h-0 flex-1")}>
      <div className="space-y-3 border-b p-4">
        {/* The buttons go below the name when the pane is too narrow for both. */}
        <div className="flex flex-wrap items-start gap-3">
          <Avatar name={from} address={m.from_address} className="size-11 text-base" />
          <div className="min-w-40 flex-1 space-y-0.5 text-sm break-words">
            <p>
              <span className="font-medium">{from}</span>
              {m.from_name && m.from_address && <span className="text-muted-foreground"> &lt;{m.from_address}&gt;</span>}
            </p>
            {m.to.length > 0 && <Recipients label="To" list={m.to} />}
            {m.cc.length > 0 && <Recipients label="Cc" list={m.cc} />}
          </div>
          <div className="ml-auto flex shrink-0 flex-col items-end gap-1">
            <div className="flex items-center gap-1">
              {canChange && reply && !composing && (
                <Button variant="ghost" size="sm" onClick={() => onCompose("reply")}>
                  <Reply aria-hidden />
                  Reply
                </Button>
              )}
              {canChange && all && !composing && (
                <Button variant="ghost" size="sm" onClick={() => onCompose("all")}>
                  <ReplyAll aria-hidden />
                  Reply all
                </Button>
              )}
              {canChange && forward && !composing && (
                <Button variant="ghost" size="sm" onClick={() => onCompose("forward")}>
                  <Forward aria-hidden />
                  Forward
                </Button>
              )}
              {canChange && entries.length > 0 && (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="ghost" size="icon-sm" aria-label="More actions">
                      <MoreHorizontal />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    {entries.map(({ choice, label, icon: Icon }) => (
                      <DropdownMenuItem key={choice} onSelect={() => onAction(choice)}>
                        <Icon aria-hidden />
                        {label}
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuContent>
                </DropdownMenu>
              )}
              {onCollapse && (
                <Button variant="ghost" size="icon-sm" aria-label="Collapse" onClick={onCollapse}>
                  <ChevronUp />
                </Button>
              )}
            </div>
            <time className="text-xs text-muted-foreground" dateTime={m.sent_at ?? m.received_at}>
              {fullDate(m.sent_at ?? m.received_at)}
            </time>
          </div>
        </div>
        <p className="text-xs text-muted-foreground">
          {m.mailbox} · {m.folder}
        </p>
        {m.ai_summary && m.ai_label && (
          <section
            aria-label="AI summary"
            className="space-y-1.5 rounded-xl border p-3.5 text-sm"
            style={{
              background: `linear-gradient(120deg, ${tint("var(--series-pass)", 12)}, ${tint("var(--metric-pink)", 12)})`,
              borderColor: tint("var(--series-pass)", 30),
            }}
          >
            <p className="flex items-center gap-2 text-xs text-muted-foreground">
              <Sparkles className="size-3.5" style={{ color: "var(--metric-pink)" }} aria-hidden />
              AI summary, may be inaccurate
              <AiLabelBadge label={m.ai_label} />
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
        {canChange && cantSend && (
          <p className="text-xs text-muted-foreground">
            {m.mailbox} {cantSend}.
          </p>
        )}
      </div>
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
    </section>
  );
}

/** Another message of the conversation: one line, until it is opened in place. */
function ThreadMessage({
  summary,
  folder,
  mailbox,
  canChange,
  onCompose,
}: {
  summary: MailSummary;
  folder: string | null; // where it is, when not with the open message (Sent, say)
  mailbox: Mailbox | undefined;
  canChange: boolean;
  onCompose: (mode: Compose) => void;
}) {
  const [open, setOpen] = useState(false);
  const full = useApi<MailMessage>(open ? `/inbox/messages/${summary.id}` : null);
  if (open && full.data) {
    return (
      <MessageView
        m={full.data}
        mailbox={mailbox}
        canChange={canChange}
        composing={false}
        onCompose={onCompose}
        entries={[]}
        onAction={() => undefined}
        onCollapse={() => setOpen(false)}
      />
    );
  }
  const from = senderOf(summary);
  return (
    <button
      type="button"
      aria-expanded={false}
      aria-busy={open && !full.error}
      onClick={() => (open ? full.reload() : setOpen(true))}
      className="flex w-full items-center gap-3 border-b px-4 py-2 text-left text-sm hover:bg-accent/60"
    >
      <Avatar name={from} address={summary.from_address} className="size-7 text-xs" />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className={cn("truncate", summary.seen ? "font-medium" : "font-semibold")}>{from}</span>
          {folder && <Badge variant="outline">{folder}</Badge>}
          <time className="ml-auto shrink-0 text-xs text-muted-foreground" dateTime={summary.received_at}>
            {fullDate(summary.received_at)}
          </time>
        </span>
        <span className="block truncate text-xs text-muted-foreground">
          {full.error ? "This message couldn't be loaded. Click to try again." : summary.snippet || " "}
        </span>
      </span>
    </button>
  );
}

/**
 * The open message. Listed as conversations, its whole conversation, newest first: the others
 * a line each until opened. The page keys it by message, so its state starts over for each one.
 */
export function ReadingPane({
  message,
  thread,
  folderName,
  mailbox,
  canChange,
  composing,
  onCompose,
  composer,
  entries,
  onAction,
  onBack,
  backOnDesktop,
}: {
  message: ApiState<MailMessage>;
  thread: MailSummary[] | undefined; // the conversation, newest first; undefined: the message alone
  folderName: (id: string) => string;
  mailbox: Mailbox | undefined;
  canChange: boolean;
  composing: boolean; // a reply or forward of the open message is open
  onCompose: (mode: Compose, id: string) => void;
  composer: ReactNode; // shown above the message, as Outlook's inline reply
  entries: ActionEntry[];
  onAction: (choice: ActionChoice) => void;
  onBack: () => void;
  backOnDesktop: boolean; // the message fills the space of the list
}) {
  const m = message.data;
  if (message.error) return <ErrorState error={message.error} onRetry={message.reload} />;
  if (!m) return <LoadingState rows={4} label="Loading the message" />;
  const shown = thread?.some((t) => t.id === m.id) ? thread : [m];
  return (
    <>
      {composer}
      <div className="relative flex items-start gap-2 px-4 pt-5">
        {/* A wash of the sender's colour, fading out below the header. */}
        <div
          aria-hidden
          className="pointer-events-none absolute inset-x-0 top-0 -z-10 h-40"
          style={{
            background: `linear-gradient(${tint(senderColor(m.from_address ?? senderOf(m)), 16)}, transparent)`,
          }}
        />
        <Button
          variant="ghost"
          size="icon-sm"
          className={cn(!backOnDesktop && "md:hidden")}
          onClick={onBack}
          aria-label="Back to the list"
        >
          <ArrowLeft />
        </Button>
        <h2 className="min-w-0 flex-1 text-xl font-semibold tracking-tight break-words">{m.subject || "(no subject)"}</h2>
      </div>
      {shown.map((t) =>
        t.id === m.id ? (
          <MessageView
            key={t.id}
            m={m}
            mailbox={mailbox}
            canChange={canChange}
            composing={composing}
            onCompose={(mode) => onCompose(mode, m.id)}
            entries={entries}
            onAction={onAction}
            alone={shown.length === 1}
          />
        ) : (
          <ThreadMessage
            key={t.id}
            summary={t}
            folder={t.folder_id === m.folder_id ? null : folderName(t.folder_id)}
            mailbox={mailbox}
            canChange={canChange}
            onCompose={(mode) => onCompose(mode, t.id)}
          />
        ),
      )}
    </>
  );
}
