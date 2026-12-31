import { AlertTriangle, CheckCircle2, RefreshCw } from "lucide-react";

import type { Mailbox, MailboxStatus } from "@/lib/types";

/** Outlook's status bar: what the list holds, and whether mail is arriving. */
export function StatusBar({
  items,
  unread,
  mailboxes,
  checking,
  offline,
}: {
  items: number | null;
  unread: number | null; // null: not known for a search or filter
  mailboxes: Mailbox[];
  checking: boolean; // "Check for new mail" is running
  offline: boolean; // the last refresh couldn't reach the server: what is shown may be old
}) {
  const names = (status: MailboxStatus) =>
    mailboxes
      .filter((m) => m.status === status)
      .map((m) => m.display_name ?? m.email_address)
      .join(", ");
  const signedOut = names("auth_failed");
  const copying = names("syncing");
  const failing = names("error");
  const [Icon, text] = offline
    ? [AlertTriangle, "Can't reach the server. Trying again…"]
    : checking
      ? [RefreshCw, "Checking for new mail…"]
      : signedOut
        ? [AlertTriangle, `${signedOut} can't sign in`]
        : copying
          ? [RefreshCw, `Copying mail from ${copying}…`]
          : failing
            ? [AlertTriangle, `Couldn't check ${failing}. Trying again soon.`]
            : [CheckCircle2, "All mailboxes up to date"];

  return (
    // The right padding keeps the text clear of the support button.
    <div className="flex items-center gap-3 border-t px-3 py-1 text-xs md:pr-10 text-muted-foreground">
      <span className="flex-1 truncate">
        {items !== null && `Items: ${items.toLocaleString("en-GB")}`}
        {items !== null && unread !== null && ` · Unread: ${unread.toLocaleString("en-GB")}`}
      </span>
      <span role="status" className="flex min-w-0 items-center gap-1.5">
        <Icon className="size-3.5 shrink-0" aria-hidden />
        <span className="truncate">{text}</span>
      </span>
    </div>
  );
}
