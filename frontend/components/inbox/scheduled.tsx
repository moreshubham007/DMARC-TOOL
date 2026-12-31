"use client";

import { AlertTriangle, CalendarClock, Paperclip } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmButton } from "@/components/confirm-button";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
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
import type { ApiState } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import type { ScheduledMail } from "@/lib/types";

import { fullDate } from "./reading-pane";

/** Tomorrow and Monday at 8:00 in the user's own time; only tomorrow on a Sunday. */
export function sendTimes(now: Date): [label: string, at: Date][] {
  const at8 = (days: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + days, 8);
  const toMonday = (8 - now.getDay()) % 7 || 7;
  const tomorrow: [string, Date] = ["Tomorrow 8:00", at8(1)];
  return toMonday === 1 ? [tomorrow] : [tomorrow, ["Monday 8:00", at8(toMonday)]];
}

/** What a datetime-local input takes: local time, without a zone. */
const localInput = (at: Date) => new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);

export function TimeDialog({ first, onPick, onClose }: { first: Date; onPick: (at: Date) => void; onClose: () => void }) {
  const [value, setValue] = useState(() => localInput(first));
  const [min] = useState(() => localInput(new Date()));
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form
          className="contents"
          onSubmit={(e) => {
            e.preventDefault();
            e.stopPropagation(); // not the message form's, when this opens from it
            onPick(new Date(value));
          }}
        >
          <DialogHeader>
            <DialogTitle>When to send it</DialogTitle>
            <DialogDescription>
              In your time zone, {Intl.DateTimeFormat().resolvedOptions().timeZone}. It goes out within about a minute
              of this time, even with your computer off.
            </DialogDescription>
          </DialogHeader>
          <Input
            type="datetime-local"
            aria-label="Date and time"
            required
            min={min}
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit">Schedule</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const PROBLEMS: Partial<Record<ScheduledMail["status"], string>> = {
  failed: "Not sent",
  unsure: "Check before resending",
  partly: "Not sent to everyone",
};
export const hasProblem = (mail: ScheduledMail) => mail.status in PROBLEMS;

/** The user's own mail waiting to go out, and what couldn't. */
export function ScheduledView({ scheduled, header }: { scheduled: ApiState<ScheduledMail[]>; header: React.ReactNode }) {
  const [moving, setMoving] = useState<ScheduledMail | null>(null);
  const { data, error, reload } = scheduled;

  async function change(request: Promise<unknown>, done: string) {
    try {
      await request;
      toast.success(done);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not change the email.");
    }
    reload();
  }
  const sendAt = (mail: ScheduledMail, at: Date | null) =>
    change(
      api(`/inbox/scheduled/${mail.id}`, { method: "PATCH", body: { send_at: at } }),
      at ? `Scheduled for ${fullDate(at.toISOString())}.` : "Sending now.",
    );

  return (
    <section aria-label="Scheduled" className="flex min-w-0 flex-1 flex-col gap-3 overflow-y-auto p-3">
      {header}
      <h2 className="font-semibold">Scheduled</h2>
      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : !data ? (
        <LoadingState />
      ) : data.length === 0 ? (
        <EmptyState
          title="Nothing scheduled"
          description="To send an email later, use the arrow next to Send. It waits here until it goes out."
        />
      ) : (
        <ul className="divide-y rounded-lg border text-sm">
          {data.map((mail) => (
            <li key={mail.id} className="flex flex-wrap items-start gap-x-4 gap-y-2 p-3">
              <div className="min-w-0 flex-1 basis-64 space-y-1">
                <p className="flex items-center gap-1.5 font-medium">
                  {hasProblem(mail) ? (
                    <AlertTriangle className="size-4 shrink-0 text-status-warning" aria-hidden />
                  ) : (
                    <CalendarClock className="size-4 shrink-0 text-(--metric-blue)" aria-hidden />
                  )}
                  {PROBLEMS[mail.status] ?? (mail.status === "sending" ? "Sending…" : fullDate(mail.send_at))}
                </p>
                {mail.error && <p>{mail.error}</p>}
                <p className="truncate">
                  {mail.subject || "(no subject)"}
                  {mail.attachments > 0 && (
                    <Paperclip role="img" aria-label="Has attachments" className="ml-1.5 inline size-3.5 text-muted-foreground" />
                  )}
                </p>
                <p className="break-words text-muted-foreground">
                  From {mail.mailbox} to {mail.recipients.join(", ")}
                </p>
                {mail.body_text && (
                  <details>
                    <summary className="cursor-pointer text-muted-foreground">Show text</summary>
                    <p className="mt-1 max-h-60 overflow-y-auto break-words whitespace-pre-wrap">{mail.body_text}</p>
                  </details>
                )}
              </div>
              {mail.status !== "sending" && (
                <div className="flex flex-wrap gap-1">
                  {mail.status !== "partly" && (
                    <>
                      <Button variant="outline" size="sm" onClick={() => void sendAt(mail, null)}>
                        Send now
                      </Button>
                      <Button variant="outline" size="sm" onClick={() => setMoving(mail)}>
                        Change time
                      </Button>
                    </>
                  )}
                  <ConfirmButton
                    label={mail.status === "waiting" ? "Cancel sending" : "Delete"}
                    variant="ghost"
                    destructive
                    title="Delete this email?"
                    description={
                      <p>
                        {mail.status === "waiting" ? "It won't be sent, and its" : "Its"} text and files are deleted
                        here. To keep the text, copy it first.
                      </p>
                    }
                    confirmLabel="Delete"
                    onConfirm={() => change(api(`/inbox/scheduled/${mail.id}`, { method: "DELETE" }), "Deleted.")}
                  />
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {moving && (
        <TimeDialog
          first={moving.status === "waiting" ? new Date(moving.send_at) : sendTimes(new Date())[0][1]}
          onPick={(at) => {
            setMoving(null);
            void sendAt(moving, at);
          }}
          onClose={() => setMoving(null)}
        />
      )}
    </section>
  );
}
