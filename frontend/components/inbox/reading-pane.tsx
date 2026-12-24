"use client";

import { ArrowLeft, Download, MoreHorizontal, Reply, ReplyAll, Send, Sparkles } from "lucide-react";
import { type FormEvent, useState } from "react";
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
import { Textarea } from "@/components/ui/textarea";
import type { ApiState } from "@/hooks/use-api";
import { api, API_BASE, ApiError } from "@/lib/api";
import { AI_LABELS, formatBytes } from "@/lib/format";
import type { MailAddress, MailAttachment, Mailbox, MailMessage, MailRecipients } from "@/lib/types";
import { cn } from "@/lib/utils";

import type { ActionChoice, ActionEntry } from "./mail-actions";

export type ReplyMode = "reply" | "all";

const SHOWN_RECIPIENTS = 3;

function addresses(list: MailAddress[]): string {
  return list.map((a) => (a.name && a.address ? `${a.name} <${a.address}>` : a.address || a.name)).join(", ");
}

function fullDate(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

function count(r: MailRecipients): number {
  return r.to.length + r.cc.length;
}

/** Why a mailbox can't send, or null when it can. */
export function cantSendFrom(box: Mailbox | undefined): string | null {
  return !box || (box.provider === "imap" && !box.smtp_host) // Google and Microsoft send over their APIs
    ? "was connected without an SMTP server, so it can only read mail"
    : box.status === "auth_failed"
      ? "can't sign in, so it can't send replies until it's reconnected"
      : null;
}

/** The replies `m` offers, or why its mailbox can't send any. */
export function replyOptions(m: MailMessage, box: Mailbox | undefined) {
  const cantSend = cantSendFrom(box);
  return {
    cantSend,
    reply: !cantSend && count(m.reply_recipients) > 0,
    all: !cantSend && count(m.reply_all_recipients) > count(m.reply_recipients),
  };
}

function initials(name: string): string {
  const words = name.split(/[\s@._-]+/).filter(Boolean);
  return ((words[0]?.[0] ?? "?") + (words.length > 1 && !name.includes("@") ? words.at(-1)![0] : "")).toUpperCase();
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
        onKeyDown={(e) => e.key === "Escape" && !text && onCancel()} // Esc closes an empty reply only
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

/** The open message. The page keys it by message, so its state starts over for each one. */
export function ReadingPane({
  message,
  mailbox,
  canChange,
  replying,
  onReply,
  onSent,
  entries,
  onAction,
  onBack,
  backOnDesktop,
}: {
  message: ApiState<MailMessage>;
  mailbox: Mailbox | undefined;
  canChange: boolean;
  replying: ReplyMode | null;
  onReply: (mode: ReplyMode | null) => void;
  onSent: () => void;
  entries: ActionEntry[];
  onAction: (choice: ActionChoice) => void;
  onBack: () => void;
  backOnDesktop: boolean; // the message fills the space of the list
}) {
  const [showImages, setShowImages] = useState(false);
  const m = message.data;

  if (message.error) return <ErrorState error={message.error} onRetry={message.reload} />;
  if (!m) return <LoadingState rows={4} label="Loading the message" />;
  const { cantSend, reply, all } = replyOptions(m, mailbox);
  const from = m.from_name || m.from_address || "Unknown sender";
  return (
    <>
      <div className="space-y-3 border-b p-4">
        <div className="flex items-start gap-2">
          <Button
            variant="ghost"
            size="icon-sm"
            className={cn(!backOnDesktop && "md:hidden")}
            onClick={onBack}
            aria-label="Back to the list"
          >
            <ArrowLeft />
          </Button>
          <h2 className="min-w-0 flex-1 text-lg font-semibold break-words">{m.subject || "(no subject)"}</h2>
        </div>
        <div className="flex items-start gap-3">
          <span
            aria-hidden
            className="flex size-9 shrink-0 items-center justify-center rounded-full bg-primary/10 text-sm font-semibold text-primary"
          >
            {initials(from)}
          </span>
          <div className="min-w-0 flex-1 space-y-0.5 text-sm break-words">
            <p>
              <span className="font-medium">{from}</span>
              {m.from_name && m.from_address && <span className="text-muted-foreground"> &lt;{m.from_address}&gt;</span>}
            </p>
            {m.to.length > 0 && <Recipients label="To" list={m.to} />}
            {m.cc.length > 0 && <Recipients label="Cc" list={m.cc} />}
          </div>
          <div className="flex shrink-0 flex-col items-end gap-1">
            {canChange && (
              <div className="flex items-center gap-1">
                {reply && !replying && (
                  <Button variant="ghost" size="sm" onClick={() => onReply("reply")}>
                    <Reply aria-hidden />
                    Reply
                  </Button>
                )}
                {all && !replying && (
                  <Button variant="ghost" size="sm" onClick={() => onReply("all")}>
                    <ReplyAll aria-hidden />
                    Reply all
                  </Button>
                )}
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
              </div>
            )}
            <time className="text-xs text-muted-foreground" dateTime={m.sent_at ?? m.received_at}>
              {fullDate(m.sent_at ?? m.received_at)}
            </time>
          </div>
        </div>
        <p className="text-xs text-muted-foreground">
          {m.mailbox} · {m.folder}
        </p>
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
        {canChange && cantSend && (
          <p className="text-xs text-muted-foreground">
            {m.mailbox} {cantSend}.
          </p>
        )}
      </div>
      {replying && (
        <ReplyForm message={m} replyAll={replying === "all"} onSent={onSent} onCancel={() => onReply(null)} />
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
