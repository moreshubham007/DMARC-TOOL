"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";

import { type ComposeMode, draftKey, type Written } from "./composer";

const UNDO_MS = 10_000;

/** Mail its writer pressed Send on. */
export interface Outgoing {
  mode: ComposeMode;
  messageId: string | null; // the message it answers or forwards
  form: FormData; // for POST /inbox/send
  written: Written; // what the composer shows again after Undo
}
type Held = { mail: Outgoing; state: "waiting" | "sending" | "unsent" };

/**
 * Holds each sent mail for 10 seconds, so it can be undone, then sends it. Leaving the inbox,
 * hiding the tab or closing it sends what is held at once: mail is never left behind unsent.
 */
export function useOutbox(onSent: (mail: Outgoing) => void) {
  const [held, setHeld] = useState<Held[]>([]);
  const timers = useRef(new Map<Outgoing, number>()); // those still waiting
  const sent = useRef(onSent);
  useEffect(() => {
    sent.current = onSent;
  });

  const mark = (mail: Outgoing, state: Held["state"]) =>
    setHeld((all) => all.map((h) => (h.mail === mail ? { mail, state } : h)));
  const drop = useCallback((mail: Outgoing) => setHeld((all) => all.filter((h) => h.mail !== mail)), []);

  const deliver = useCallback(
    async (mail: Outgoing) => {
      window.clearTimeout(timers.current.get(mail));
      timers.current.delete(mail);
      mark(mail, "sending");
      try {
        const { refused } = await api<{ refused: string[] }>("/inbox/send", { method: "POST", body: mail.form });
        if (refused.length > 0) toast.warning(`Sent, but the mail server refused ${refused.join(", ")}.`);
        else toast.success("Sent.");
        drop(mail);
        sent.current(mail);
      } catch (err) {
        toast.error(err instanceof ApiError ? err.message : "Could not send the message.");
        mark(mail, "unsent");
        // Its text also comes back as a draft, for when the inbox was left meanwhile.
        const key = draftKey(mail.mode, mail.messageId);
        if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(mail.written.draft));
      }
    },
    [drop],
  );

  useEffect(() => {
    const waiting = timers.current;
    const sendAll = () => [...waiting.keys()].forEach((mail) => void deliver(mail));
    const hidden = () => document.visibilityState === "hidden" && sendAll();
    document.addEventListener("visibilitychange", hidden);
    return () => {
      document.removeEventListener("visibilitychange", hidden);
      sendAll();
    };
  }, [deliver]);

  const busy = held.length > 0;
  useEffect(() => {
    if (!busy) return;
    const ask = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [busy]);

  return {
    held,
    send(mail: Outgoing) {
      setHeld((all) => [...all, { mail, state: "waiting" }]);
      timers.current.set(mail, window.setTimeout(() => void deliver(mail), UNDO_MS));
    },
    /** Stop it, or let go of unsent mail, to write on. False when another draft is in its place. */
    takeBack(mail: Outgoing): boolean {
      window.clearTimeout(timers.current.get(mail));
      timers.current.delete(mail);
      const kept = localStorage.getItem(draftKey(mail.mode, mail.messageId));
      if (kept && kept !== JSON.stringify(mail.written.draft)) {
        mark(mail, "unsent");
        toast.error("Not sent. Send or discard the email you're writing now, then open this one.");
        return false;
      }
      drop(mail);
      return true;
    },
  };
}

export function OutboxBar({ held, onOpen }: { held: Held[]; onOpen: (mail: Outgoing) => void }) {
  return (
    // Above the support button and the other notices, which come up at the bottom right.
    <div aria-live="polite" className="pointer-events-none fixed inset-x-4 bottom-20 z-40 flex flex-col items-end gap-2">
      {held.map(({ mail, state }, i) => (
        <div
          key={i}
          className="pointer-events-auto flex max-w-full items-center gap-3 rounded-lg bg-foreground py-2 pr-2 pl-4 text-sm text-background shadow-lg"
        >
          <span className="truncate">
            {state === "unsent" ? "Not sent: " : "Sending "}
            {mail.written.draft.subject || "(no subject)"}
            {state !== "unsent" && "…"}
          </span>
          {state !== "sending" && (
            <Button size="sm" onClick={() => onOpen(mail)}>
              {state === "waiting" ? "Undo" : "Open"}
            </Button>
          )}
        </div>
      ))}
    </div>
  );
}
