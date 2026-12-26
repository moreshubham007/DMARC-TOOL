"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { useAuth } from "@/components/auth-provider";
import { FormMessage } from "@/components/form";
import { Button } from "@/components/ui/button";

// Where a Microsoft 365 admin lands after approving Inbox Fairy for their organization: the API's
// sign-in callback sends them here, signed in to Inbox Fairy or not. Only these texts are shown,
// since anyone can make a link with any outcome.
const OUTCOMES = {
  granted: {
    ok: true,
    text: "Inbox Fairy is approved for your organization. Its people can now connect their Microsoft 365 mailboxes, wherever IMAP is on for the mailbox.",
  },
  declined: {
    ok: false,
    text: "Inbox Fairy wasn't approved: the request was cancelled. To approve it, open the link again and select Accept.",
  },
  failed: {
    ok: false,
    text: "Microsoft couldn't approve Inbox Fairy. Open the link again, signed in as an admin who can approve apps, such as a Global Administrator or Cloud Application Administrator.",
  },
};

export default function AdminConsentPage() {
  const given = useSearchParams().get("outcome");
  const outcome = OUTCOMES[given === "granted" || given === "declined" ? given : "failed"];
  const { status } = useAuth();
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Microsoft 365 approval</h1>
      <FormMessage error={outcome.ok ? null : outcome.text} success={outcome.ok ? outcome.text : null} />
      {status === "authenticated" && (
        <Button asChild className="w-full">
          <Link href="/inbox/accounts">Go to Mailboxes</Link>
        </Button>
      )}
    </div>
  );
}
