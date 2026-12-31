"use client";

import { AlertTriangle, CalendarClock, Paperclip, Send } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmButton } from "@/components/confirm-button";
import { useTimeZone } from "@/components/time-zone";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import type { ApiState } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import type { ScheduledMail } from "@/lib/types";
import { cn } from "@/lib/utils";

import { Avatar, tint } from "./colors";
import { FairyMail } from "./fairy-mail";
import { dateIn, sendTimes, TimeDialog } from "./time-dialog";

const PROBLEMS: Partial<Record<ScheduledMail["status"], string>> = {
  failed: "Not sent",
  unsure: "Check before resending",
  partly: "Not sent to everyone",
};
export const hasProblem = (mail: ScheduledMail) => mail.status in PROBLEMS;

/** The day it goes out, as a page of a calendar. */
function DayLeaf({ at, zone, color }: { at: Date; zone: string; color: string }) {
  const part = (options: Intl.DateTimeFormatOptions) => at.toLocaleDateString("en-GB", { ...options, timeZone: zone });
  return (
    <span
      aria-hidden
      className="flex w-14 shrink-0 flex-col overflow-hidden rounded-xl border bg-card text-center shadow-xs"
      style={{ borderColor: tint(color, 40) }}
    >
      <span className="py-0.5 text-[0.6875rem] font-semibold uppercase" style={{ background: tint(color, 24) }}>
        {part({ month: "short" })}
      </span>
      <span className="pt-0.5 text-xl leading-tight font-semibold tabular-nums">{part({ day: "numeric" })}</span>
      <span className="pb-1 text-[0.6875rem] leading-tight text-muted-foreground">{part({ weekday: "short" })}</span>
    </span>
  );
}

/** The user's own mail waiting to go out, and what couldn't. */
export function ScheduledView({ scheduled, header }: { scheduled: ApiState<ScheduledMail[]>; header: React.ReactNode }) {
  const { home } = useTimeZone();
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
      at ? `Scheduled for ${dateIn(home, at)}.` : "Sending now.",
    );

  return (
    <section aria-label="Scheduled" className="flex min-w-0 flex-1 flex-col gap-3 overflow-y-auto p-3">
      {header}
      <div className="flex items-center gap-2.5">
        <span
          aria-hidden
          className="flex size-9 items-center justify-center rounded-xl text-(--metric-teal)"
          style={{ background: tint("var(--metric-teal)") }}
        >
          <CalendarClock className="size-4.5" />
        </span>
        <h2 className="text-lg font-semibold tracking-tight">Scheduled</h2>
      </div>
      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : !data ? (
        <LoadingState />
      ) : data.length === 0 ? (
        <div className="m-auto flex flex-col items-center gap-2 p-6 text-center text-sm">
          <FairyMail className="mb-3 w-52" />
          <p className="text-base font-medium">Nothing scheduled</p>
          <p className="max-w-sm text-muted-foreground">
            To send an email later, use the arrow next to Send. It waits here until it goes out.
          </p>
        </div>
      ) : (
        <ul className="space-y-2.5 text-sm">
          {data.map((mail) => (
            <li
              key={mail.id}
              className={cn(
                "flex flex-wrap items-start gap-x-4 gap-y-3 rounded-2xl border bg-card p-3.5 transition-shadow hover:shadow-md",
                hasProblem(mail) && "border-status-warning/40 bg-status-warning/5",
              )}
            >
              <DayLeaf
                at={new Date(mail.send_at)}
                zone={home}
                color={hasProblem(mail) ? "var(--status-warning)" : "var(--metric-teal)"}
              />
              <div className="min-w-0 flex-1 basis-52 space-y-1.5">
                <p
                  className={cn(
                    "flex w-fit max-w-full items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium",
                    hasProblem(mail) ? "bg-status-warning/15" : "bg-(--metric-teal)/12",
                  )}
                >
                  {hasProblem(mail) ? (
                    <AlertTriangle className="size-3.5 shrink-0 text-status-warning" aria-hidden />
                  ) : (
                    <CalendarClock className="size-3.5 shrink-0 text-(--metric-teal)" aria-hidden />
                  )}
                  {PROBLEMS[mail.status] ?? (mail.status === "sending" ? "Sending…" : dateIn(home, new Date(mail.send_at)))}
                </p>
                <p className="truncate text-base font-semibold">
                  {mail.subject || "(no subject)"}
                  {mail.attachments > 0 && (
                    <Paperclip role="img" aria-label="Has attachments" className="ml-1.5 inline size-3.5 text-muted-foreground" />
                  )}
                </p>
                {mail.error && <p>{mail.error}</p>}
                <div className="flex items-center gap-2">
                  <span className="flex shrink-0 -space-x-1.5 max-sm:hidden" aria-hidden>
                    {mail.recipients.slice(0, 3).map((address) => (
                      <span key={address} className="rounded-full bg-card ring-2 ring-card">
                        <Avatar name={address} address={address} className="size-6 text-[0.6875rem]" />
                      </span>
                    ))}
                  </span>
                  <p className="min-w-0 break-words text-muted-foreground">
                    From {mail.mailbox} to {mail.recipients.join(", ")}
                  </p>
                </div>
                {mail.body_text && (
                  <details>
                    <summary className="w-fit cursor-pointer text-muted-foreground">Show text</summary>
                    <p className="mt-1.5 max-h-60 overflow-y-auto rounded-xl bg-muted/60 p-3 break-words whitespace-pre-wrap">{mail.body_text}</p>
                  </details>
                )}
              </div>
              {mail.status !== "sending" && (
                <div className="flex flex-wrap gap-1">
                  {mail.status !== "partly" && (
                    <>
                      <Button variant="outline" size="sm" className="rounded-full" onClick={() => void sendAt(mail, null)}>
                        <Send aria-hidden />
                        Send now
                      </Button>
                      <Button variant="outline" size="sm" className="rounded-full" onClick={() => setMoving(mail)}>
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
          first={moving.status === "waiting" ? new Date(moving.send_at) : sendTimes(new Date(), home)[0][1]}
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
