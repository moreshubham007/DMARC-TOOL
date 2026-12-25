"use client";

import { CircleHelp, Wrench } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { StatusBadge, SupportStatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { SUPPORT_REPLY_HOURS, TOPIC_LABEL } from "@/lib/support";
import type { PlatformSupportTicket, PlatformSupportTicketDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

function KindBadge({ kind }: { kind: "request" | "case" }) {
  return kind === "case" ? (
    <StatusBadge tone="warning" icon={Wrench}>
      Case
    </StatusBadge>
  ) : (
    <StatusBadge tone="neutral" icon={CircleHelp}>
      Request
    </StatusBadge>
  );
}

/** The whole conversation, fetched when opened. Replies are sent by email, not here. */
function ConversationDialog({ ticket, onChanged }: { ticket: PlatformSupportTicket; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const detail = useApi<PlatformSupportTicketDetail>(open ? `/platform/support/tickets/${ticket.id}` : null);
  const [busy, setBusy] = useState(false);

  async function close() {
    setBusy(true);
    try {
      await api(`/platform/support/tickets/${ticket.id}/close`, { method: "POST" });
      toast.success(`${ticket.reference} closed.`);
      setOpen(false);
      onChanged();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not close it.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" aria-label={`Open ${ticket.reference}`}>
          Open
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {ticket.reference} · {TOPIC_LABEL[ticket.topic]}
          </DialogTitle>
          <DialogDescription>
            {ticket.requester_email}
            {ticket.organization_name ? ` · ${ticket.organization_name}` : ""}. Reply to the email
            about it; your reply appears in their chat.
          </DialogDescription>
        </DialogHeader>
        {detail.error ? (
          <ErrorState error={detail.error} onRetry={detail.reload} />
        ) : !detail.data ? (
          <LoadingState rows={3} />
        ) : (
          <ul className="space-y-2">
            {detail.data.messages.map((m, i) => (
              <li
                key={i}
                className={cn("rounded-lg px-3 py-2 text-sm", m.author === "support" ? "bg-muted" : "border")}
              >
                <p className="text-xs text-muted-foreground">
                  {m.author === "support" ? "Support" : "Customer"} · {formatDateTime(m.created_at)}
                </p>
                <p className="whitespace-pre-wrap break-words">{m.body}</p>
              </li>
            ))}
          </ul>
        )}
        {ticket.status !== "closed" && (
          <div className="flex justify-end">
            <Button variant="outline" onClick={() => void close()} disabled={busy}>
              {busy ? "Closing…" : "Close conversation"}
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function PlatformSupportPage() {
  const [showClosed, setShowClosed] = useState(false);
  const tickets = useApi<PlatformSupportTicket[]>("/platform/support/tickets", {
    include_closed: showClosed ? "true" : undefined,
  });
  const overdue = (tickets.data ?? []).filter((t) => t.overdue).length;

  return (
    <>
      <PageHeader
        title="Support"
        description={`Requests and cases from the chat. Each message is emailed to the support inbox; reply to that email and the customer sees it in their chat. Replies are due within ${SUPPORT_REPLY_HOURS} hours.`}
        actions={
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />
            Show closed
          </label>
        }
      />
      {overdue > 0 && (
        <p role="status" className="text-sm font-medium text-status-critical">
          {overdue} overdue: no reply within {SUPPORT_REPLY_HOURS} hours.
        </p>
      )}
      {tickets.error ? (
        <ErrorState error={tickets.error} onRetry={tickets.reload} />
      ) : !tickets.data ? (
        <LoadingState rows={4} />
      ) : tickets.data.length === 0 ? (
        <EmptyState title="Nothing waiting" description="New requests and cases from the chat appear here." />
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Conversation</TableHead>
              <TableHead>From</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Reply due</TableHead>
              <TableHead className="sr-only">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {tickets.data.map((t) => (
              <TableRow key={t.id}>
                <TableCell>
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{t.reference}</span>
                    <KindBadge kind={t.kind} />
                  </div>
                  <div className="text-xs text-muted-foreground">{TOPIC_LABEL[t.topic]}</div>
                </TableCell>
                <TableCell>
                  <div>{t.requester_email}</div>
                  <div className="text-xs text-muted-foreground">{t.organization_name ?? "–"}</div>
                </TableCell>
                <TableCell>
                  <SupportStatusBadge ticket={t} />
                </TableCell>
                <TableCell className="text-sm">{t.reply_due_at ? formatDateTime(t.reply_due_at) : "–"}</TableCell>
                <TableCell className="text-right">
                  <ConversationDialog ticket={t} onChanged={tickets.reload} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <PlatformSupportPage />
    </RequirePlatformAdmin>
  );
}
