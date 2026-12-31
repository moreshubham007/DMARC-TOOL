"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect } from "react";

import { SIGN_IN_WINDOW } from "@/lib/mailbox-sign-in";

// Where the API's sign-in callback sends the window that signed in with Google or Microsoft: it
// hands the outcome to the Mailboxes page that opened it, and closes.
export default function MailboxSignInPage() {
  const outcome = useSearchParams().get("oauth") ?? "failed";
  const router = useRouter();

  useEffect(() => {
    const channel = new BroadcastChannel(SIGN_IN_WINDOW);
    channel.postMessage(outcome);
    channel.close();
    window.close();
    // Still open: not a window the Mailboxes page opened (popups were blocked, so the whole page
    // came here), and the browser keeps it.
    if (!window.closed) router.replace(`/inbox/accounts?oauth=${encodeURIComponent(outcome)}`);
  }, [outcome, router]);

  return (
    <p role="status" className="text-center text-sm text-muted-foreground">
      Finishing sign-in…
    </p>
  );
}
