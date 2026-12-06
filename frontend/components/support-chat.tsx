"use client";

import { ChevronLeft, MessageCircle, Plus, Send, X } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/states";
import { SupportStatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { SUPPORT_REPLY_HOURS, SUPPORT_TOPICS, TOPIC_LABEL } from "@/lib/support";
import type { SupportTicket, SupportTicketDetail, SupportTopic } from "@/lib/types";
import { cn } from "@/lib/utils";

const LIST_POLL_MS = 60_000;
const OPEN_POLL_MS = 20_000; // replies arrive by email, read every minute on the server

/** Reload `reload` every `ms` while `active`. */
function usePolling(active: boolean, reload: () => void, ms: number) {
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(reload, ms);
    return () => window.clearInterval(id);
  }, [active, reload, ms]);
}

function MessageBox({
  label,
  busy,
  onSend,
}: {
  label: string;
  busy: boolean;
  onSend: (text: string) => Promise<boolean>;
}) {
  const [text, setText] = useState("");
  async function send() {
    if (!text.trim() || busy) return;
    if (await onSend(text)) setText("");
  }
  return (
    <div className="flex items-end gap-2 border-t p-2">
      <Textarea
        aria-label={label}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            void send();
          }
        }}
        maxLength={5000}
        rows={2}
        className="max-h-32 min-h-10 resize-none"
        placeholder="Write a message… (Shift+Enter for a new line)"
      />
      <Button size="icon" onClick={() => void send()} disabled={busy || !text.trim()} aria-label="Send">
        <Send />
      </Button>
    </div>
  );
}

function Conversation({ id, onChanged }: { id: string; onChanged: () => void }) {
  const ticket = useApi<SupportTicketDetail>(`/support/tickets/${id}`);
  const [busy, setBusy] = useState(false);
  usePolling(true, ticket.reload, OPEN_POLL_MS);

  async function send(text: string) {
    setBusy(true);
    try {
      await api(`/support/tickets/${id}/messages`, { method: "POST", body: { message: text } });
      ticket.reload();
      onChanged();
      return true;
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not send the message.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (ticket.error) return <ErrorState error={ticket.error} onRetry={ticket.reload} />;
  if (!ticket.data) return <LoadingState rows={3} />;
  const t = ticket.data;
  return (
    <>
      <div className="flex-1 space-y-2 overflow-y-auto p-3" aria-live="polite">
        {t.messages.map((m, i) => (
          <div
            key={i}
            className={cn(
              "max-w-[85%] rounded-lg px-3 py-2 text-sm",
              m.author === "customer" ? "ml-auto bg-primary text-primary-foreground" : "bg-muted",
            )}
          >
            <p className="sr-only">{m.author === "customer" ? "You" : "Support"}:</p>
            <p className="whitespace-pre-wrap break-words">{m.body}</p>
            <p className="mt-1 text-[11px] opacity-70">
              {m.author === "support" ? "Support · " : ""}
              {formatDateTime(m.created_at)}
            </p>
          </div>
        ))}
        {t.status === "waiting" && (
          <p className="pt-1 text-center text-xs text-muted-foreground">
            {t.overdue
              ? "This is taking longer than usual. We're on it."
              : `We reply within ${SUPPORT_REPLY_HOURS} hours, by ${formatDateTime(t.reply_due_at)}.`}
          </p>
        )}
      </div>
      <MessageBox label="Your message" busy={busy} onSend={send} />
    </>
  );
}

function NewConversation({ onOpened }: { onOpened: (ticket: SupportTicketDetail) => void }) {
  const [topic, setTopic] = useState<SupportTopic>("question");
  const [busy, setBusy] = useState(false);

  async function send(text: string) {
    setBusy(true);
    try {
      const ticket = await api<SupportTicketDetail>("/support/tickets", {
        method: "POST",
        body: { topic, message: text },
      });
      onOpened(ticket);
      return true;
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not send the message.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        <div className="space-y-1.5">
          <Label htmlFor="support-topic">What is it about?</Label>
          <Select value={topic} onValueChange={(v) => setTopic(v as SupportTopic)}>
            <SelectTrigger id="support-topic" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SUPPORT_TOPICS.map((t) => (
                <SelectItem key={t.value} value={t.value}>
                  {t.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <p className="text-xs text-muted-foreground">
          Our team replies within {SUPPORT_REPLY_HOURS} hours, right here in this chat.
        </p>
      </div>
      <MessageBox label="Your message" busy={busy} onSend={send} />
    </>
  );
}

/** The support chat bubble in the bottom-right corner of every app page. */
export function SupportChat() {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<"list" | "new" | string>("list");
  const tickets = useApi<SupportTicket[]>("/support/tickets");
  usePolling(true, tickets.reload, LIST_POLL_MS);
  const replied = (tickets.data ?? []).filter((t) => t.status === "answered").length;
  const current = tickets.data?.find((t) => t.id === view);

  return (
    <>
      {open && (
        <section
          role="dialog"
          aria-label="Support chat"
          className="animate-in fade-in zoom-in-95 slide-in-from-bottom-2 origin-bottom-right duration-200 fixed right-4 bottom-20 z-40 flex h-[min(32rem,calc(100dvh-7rem))] w-[min(24rem,calc(100vw-2rem))] flex-col overflow-hidden rounded-xl border bg-card shadow-2xl"
        >
          <header className="dark header-gloss flex items-center gap-1 px-2 py-2">
            {view !== "list" && (
              <Button variant="ghost" size="icon-sm" onClick={() => setView("list")} aria-label="Back to conversations">
                <ChevronLeft />
              </Button>
            )}
            <h2 className="flex-1 truncate px-1 text-sm font-semibold">
              {view === "list"
                ? "Support"
                : view === "new"
                  ? "New conversation"
                  : current
                    ? `${current.reference} · ${TOPIC_LABEL[current.topic]}`
                    : "Conversation"}
            </h2>
            <Button variant="ghost" size="icon-sm" onClick={() => setOpen(false)} aria-label="Close support chat">
              <X />
            </Button>
          </header>
          {view === "list" ? (
            <div className="flex-1 space-y-3 overflow-y-auto p-3">
              <p className="text-sm text-muted-foreground">
                Questions, problems or ideas? Write to us. We reply within {SUPPORT_REPLY_HOURS}{" "}
                hours.
              </p>
              <Button className="w-full" onClick={() => setView("new")}>
                <Plus /> New conversation
              </Button>
              {tickets.error ? (
                <ErrorState error={tickets.error} onRetry={tickets.reload} />
              ) : !tickets.data ? (
                <LoadingState rows={2} />
              ) : (
                <ul className="space-y-2">
                  {tickets.data.map((t) => (
                    <li key={t.id}>
                      <button
                        type="button"
                        onClick={() => setView(t.id)}
                        className="w-full rounded-lg border p-2.5 text-left text-sm hover:bg-muted"
                      >
                        <span className="flex items-center justify-between gap-2">
                          <span className="font-medium">
                            {t.reference} · {TOPIC_LABEL[t.topic]}
                          </span>
                          <SupportStatusBadge ticket={t} />
                        </span>
                        <span className="text-xs text-muted-foreground">
                          Updated {formatDateTime(t.updated_at)}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ) : view === "new" ? (
            <NewConversation
              onOpened={(ticket) => {
                tickets.reload();
                setView(ticket.id);
              }}
            />
          ) : (
            <Conversation key={view} id={view} onChanged={tickets.reload} />
          )}
        </section>
      )}
      <Button
        size="icon-lg"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-label={open ? "Close support chat" : replied ? `Support chat, ${replied} new replies` : "Support chat"}
        className="fixed right-4 bottom-4 z-40 size-12 rounded-full shadow-lg transition-transform hover:scale-105"
      >
        {open ? <X className="size-5" /> : <MessageCircle className="size-5" />}
        {!open && replied > 0 && (
          <span className="absolute -top-1 -right-1 flex size-5 items-center justify-center rounded-full bg-red-600 text-[11px] font-semibold text-white">
            {replied}
          </span>
        )}
      </Button>
    </>
  );
}
