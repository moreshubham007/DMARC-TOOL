"use client";

import { Plus } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { FormDialog } from "@/components/form-dialog";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { MailboxStatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import {
  DialogClose,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useApi, usePolling } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { can, ROLE_LABELS } from "@/lib/permissions";
import type { Mailbox, MailboxMember } from "@/lib/types";
import { leaveTo } from "@/lib/utils";

const POLL_MS = 15_000; // while a first copy runs, so the status turns to Connected on its own

// How a sign-in with Google or Microsoft ended: the API sends the browser back here with
// ?oauth=<outcome>. Only these texts are shown, since anyone can make a link with any outcome.
const OUTCOMES: Record<string, string> = {
  connected: "Mailbox connected. Its mail is being copied now.",
  reconnected: "Mailbox reconnected.",
  denied: "The sign-in was cancelled.",
  blocked: "Your organization's admin hasn't allowed Inbox Fairy to read mail. Ask them to allow it.",
  expired: "The sign-in expired or was started in another session. Try again.",
  scope: "Allow access to your mail when you sign in: Inbox Fairy needs it to copy and answer your mail.",
  wrong_account: "You signed in to a different account. Reconnect with the mailbox's own account.",
  exists: "That mailbox is already connected.",
  limit: "Your plan's mailbox limit is reached. Upgrade your plan to connect more.",
  failed: "Could not connect the mailbox. Try again in a minute.",
};

const SIGN_IN_LABELS: Partial<Record<Mailbox["provider"], string>> = {
  google: "Google",
  microsoft: "Microsoft",
};

/** Sends the browser to the provider's sign-in page; it comes back with ?oauth=<outcome>. */
async function signIn(provider: Mailbox["provider"], accountId?: string, syncFrom: string | null = null) {
  try {
    const { url } = await api<{ url: string }>(`/inbox/oauth/${provider}/start`, {
      method: "POST",
      body: { account_id: accountId ?? null, sync_from: syncFrom },
    });
    leaveTo(url);
  } catch (err) {
    toast.error(err instanceof ApiError ? err.message : "Could not start the sign-in.");
  }
}

const HISTORY_DAYS = 90; // the server's INBOX_HISTORY_DAYS: older mail is never copied

/** The day `days` ago in the browser's time zone, as yyyy-mm-dd for a date input. */
function daysAgo(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
}

/** The start chosen in SyncStartField, as the API takes it. Null: the last 90 days. */
function syncFrom(start: string, form: FormData): string | null {
  if (start === "now") return new Date().toISOString();
  if (start === "date") return new Date(`${form.get("sync_from_date")}T00:00`).toISOString(); // midnight here
  return null;
}

/** Which mail a new mailbox copies: the last 90 days, only new mail, or mail from a chosen day. */
function SyncStartField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <>
      <div className="space-y-1.5">
        <Label htmlFor="sync-start">Mail to copy</Label>
        <Select value={value} onValueChange={onChange}>
          <SelectTrigger id="sync-start" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="history">The last {HISTORY_DAYS} days</SelectItem>
            <SelectItem value="now">Only new mail, from now on</SelectItem>
            <SelectItem value="date">Mail from a date you choose</SelectItem>
          </SelectContent>
        </Select>
      </div>
      {value === "date" && (
        <Field
          label="Start date"
          name="sync_from_date"
          type="date"
          required
          min={daysAgo(HISTORY_DAYS)}
          max={daysAgo(0)}
          hint="Mail that arrived before this day isn't copied."
        />
      )}
    </>
  );
}

/** Asks which mail to copy, then sends the browser to the provider's sign-in page. */
function SignInForm({ provider }: { provider: Mailbox["provider"] }) {
  const [start, setStart] = useState("history");
  const label = SIGN_IN_LABELS[provider];
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void signIn(provider, undefined, syncFrom(start, new FormData(event.currentTarget)));
      }}
      className="space-y-4"
    >
      <DialogHeader>
        <DialogTitle>Connect with {label}</DialogTitle>
        <DialogDescription>
          Choose which mail to copy, then sign in with {label} and allow access to your mail.
        </DialogDescription>
      </DialogHeader>
      <SyncStartField value={start} onChange={setStart} />
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit">Continue to {label}</Button>
      </DialogFooter>
    </form>
  );
}

// Outlook and Microsoft 365 are left out on purpose: Microsoft turned off password sign-in
// for IMAP, so they need Microsoft sign-in.
const PRESETS: Record<string, { label: string; imap: string; smtp: string; smtpPort: number; help: string }> = {
  gmail: {
    label: "Gmail",
    imap: "imap.gmail.com",
    smtp: "smtp.gmail.com",
    smtpPort: 465,
    help: "Use an app password: turn on 2-Step Verification, then create one under App passwords in your Google Account.",
  },
  yahoo: {
    label: "Yahoo Mail",
    imap: "imap.mail.yahoo.com",
    smtp: "smtp.mail.yahoo.com",
    smtpPort: 465,
    help: "Use an app password, created in the security settings of your Yahoo account.",
  },
  zoho: {
    label: "Zoho Mail",
    imap: "imappro.zoho.com",
    smtp: "smtppro.zoho.com",
    smtpPort: 465,
    help: "Turn on IMAP access in Zoho Mail's settings. With two-factor sign-in, use an app-specific password. For a personal Zoho account, choose Other with imap.zoho.com and smtp.zoho.com.",
  },
  zoho_in: {
    label: "Zoho Mail (India data centre)",
    imap: "imappro.zoho.in",
    smtp: "smtppro.zoho.in",
    smtpPort: 465,
    help: "Turn on IMAP access in Zoho Mail's settings. With two-factor sign-in, use an app-specific password.",
  },
  godaddy: {
    label: "GoDaddy Workspace Email",
    imap: "imap.secureserver.net",
    smtp: "smtpout.secureserver.net",
    smtpPort: 465,
    help: "Use the mailbox's password.",
  },
  icloud: {
    label: "iCloud Mail",
    imap: "imap.mail.me.com",
    smtp: "smtp.mail.me.com",
    smtpPort: 587,
    help: "Use an app-specific password, created at account.apple.com.",
  },
  fastmail: {
    label: "Fastmail",
    imap: "imap.fastmail.com",
    smtp: "smtp.fastmail.com",
    smtpPort: 465,
    help: "Use an app password, created in Fastmail's settings.",
  },
};

/** Connects a mailbox, or signs `mailbox` in again with a new password when given. */
function MailboxForm({
  mailbox,
  microsoft = false,
  onSaved,
}: {
  mailbox?: Mailbox;
  microsoft?: boolean; // Microsoft sign-in is set up
  onSaved: () => void;
}) {
  const [preset, setPreset] = useState(mailbox ? "other" : "gmail");
  const [start, setStart] = useState("history");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const chosen = PRESETS[preset];

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "").trim() || null;
    const server = chosen
      ? { imap_host: chosen.imap, imap_port: 993, smtp_host: chosen.smtp, smtp_port: chosen.smtpPort, username: null }
      : {
          imap_host: text("imap_host"),
          imap_port: Number(text("imap_port") ?? 993),
          smtp_host: text("smtp_host"),
          smtp_port: Number(text("smtp_port") ?? 465),
          username: text("username"),
        };
    const identity = mailbox
      ? {}
      : { email_address: text("email_address"), display_name: text("display_name"), sync_from: syncFrom(start, form) };
    setBusy(true);
    setError(null);
    try {
      await api(mailbox ? `/inbox/accounts/${mailbox.id}/reconnect` : "/inbox/accounts", {
        method: "POST",
        body: { ...identity, ...server, password: form.get("password") },
      });
      toast.success(mailbox ? "Mailbox reconnected." : "Mailbox connected. Its mail is being copied now.");
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not connect the mailbox.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <DialogHeader>
        <DialogTitle>{mailbox ? `Reconnect ${mailbox.email_address}` : "Connect a mailbox"}</DialogTitle>
        <DialogDescription>
          {mailbox
            ? "Enter the mailbox's current password. We check that it signs in before saving it."
            : `We sign in over IMAP to copy your mail, and over SMTP to send your replies. The password is stored encrypted. ${
                microsoft
                  ? "For Outlook and Microsoft 365 mailboxes, use Connect with Microsoft instead."
                  : "Outlook and Microsoft 365 mailboxes need Microsoft sign-in, which isn't set up on this server."
              }`}
        </DialogDescription>
      </DialogHeader>
      <FormMessage error={error} />
      {!mailbox && (
        <>
          <Field label="Email address" name="email_address" type="email" autoComplete="off" required />
          <Field
            label="Name (optional)"
            name="display_name"
            autoComplete="off"
            hint="Shown in the inbox instead of the address, such as Sales, and as the sender name when its sent mail has none."
          />
          <div className="space-y-1.5">
            <Label htmlFor="mailbox-provider">Provider</Label>
            <Select value={preset} onValueChange={setPreset}>
              <SelectTrigger id="mailbox-provider" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {Object.entries(PRESETS).map(([key, p]) => (
                  <SelectItem key={key} value={key}>
                    {p.label}
                  </SelectItem>
                ))}
                <SelectItem value="other">Other (IMAP)</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </>
      )}
      {!chosen && (
        <>
          <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
            <Field label="IMAP server" name="imap_host" required defaultValue={mailbox?.imap_host} />
            <Field label="IMAP port" name="imap_port" type="number" defaultValue={mailbox?.imap_port ?? 993} />
          </div>
          <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
            <Field
              label="SMTP server"
              name="smtp_host"
              defaultValue={mailbox?.smtp_host ?? undefined}
              hint="Needed to send replies. Leave it empty to only read mail."
            />
            <Field label="SMTP port" name="smtp_port" type="number" defaultValue={mailbox?.smtp_port ?? 465} />
          </div>
          <Field
            label="Username (optional)"
            name="username"
            autoComplete="off"
            defaultValue={mailbox?.username}
            hint="Leave it empty to sign in with the email address. Only encrypted connections are used: IMAP on port 993, SMTP on 465 or 587."
          />
        </>
      )}
      <Field
        label="Password"
        name="password"
        type="password"
        autoComplete="new-password"
        required
        hint={chosen?.help ?? "The mailbox's password, or an app password if your provider uses them."}
      />
      {!mailbox && <SyncStartField value={start} onChange={setStart} />}
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" disabled={busy}>
          {busy ? "Checking sign-in…" : mailbox ? "Reconnect" : "Connect"}
        </Button>
      </DialogFooter>
    </form>
  );
}

/** Chooses which members may read a mailbox's mail. */
function MailboxAccessForm({ mailbox, onSaved }: { mailbox: Mailbox; onSaved: () => void }) {
  const members = useApi<MailboxMember[]>(`/inbox/accounts/${mailbox.id}/access`);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const userIds = new FormData(event.currentTarget).getAll("user_ids");
    setBusy(true);
    setError(null);
    try {
      await api(`/inbox/accounts/${mailbox.id}/access`, { method: "PUT", body: { user_ids: userIds } });
      toast.success("Access saved.");
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save access.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <DialogHeader>
        <DialogTitle>Who can read {mailbox.email_address}</DialogTitle>
        <DialogDescription>
          Ticked members see this mailbox in the master inbox. Viewers can only read.
        </DialogDescription>
      </DialogHeader>
      <FormMessage error={error} />
      {members.error ? (
        <ErrorState error={members.error} onRetry={members.reload} />
      ) : members.loading || !members.data ? (
        // Not the cached list from an earlier visit: saving it could undo someone else's change.
        <LoadingState label="Loading members" />
      ) : (
        <fieldset className="space-y-2">
          <legend className="sr-only">Members</legend>
          {members.data.map((m) => (
            <label key={m.user_id} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                name="user_ids"
                value={m.user_id}
                defaultChecked={m.has_access}
                className="size-4 accent-primary"
              />
              <span className="min-w-0 flex-1 truncate">
                {m.full_name ? `${m.full_name} (${m.email})` : m.email}
              </span>
              <span className="text-xs text-muted-foreground">{ROLE_LABELS[m.role]}</span>
            </label>
          ))}
        </fieldset>
      )}
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" disabled={busy || members.loading || !members.data}>
          {busy ? "Saving…" : "Save"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function MailboxActions({ mailbox, onChanged }: { mailbox: Mailbox; onChanged: () => void }) {
  const paused = mailbox.status === "paused";
  const password = mailbox.provider === "imap"; // the others reconnect by signing in again
  const reconnect = (
    <Button
      variant={mailbox.status === "auth_failed" ? "outline" : "ghost"}
      size="sm"
      aria-label={`Reconnect ${mailbox.email_address}`}
      onClick={password ? undefined : () => void signIn(mailbox.provider, mailbox.id)}
    >
      Reconnect
    </Button>
  );

  async function setPaused(value: boolean) {
    try {
      await api(`/inbox/accounts/${mailbox.id}`, { method: "PATCH", body: { paused: value } });
      toast.success(value ? "Mailbox paused." : "Mailbox resumed.");
      onChanged();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not change the mailbox.");
    }
  }

  return (
    <div className="flex justify-end gap-1">
      <Button
        variant="ghost"
        size="sm"
        aria-label={`${paused ? "Resume" : "Pause"} ${mailbox.email_address}`}
        onClick={() => void setPaused(!paused)}
      >
        {paused ? "Resume" : "Pause"}
      </Button>
      <FormDialog
        trigger={
          <Button variant="ghost" size="sm" aria-label={`Access ${mailbox.email_address}`}>
            Access
          </Button>
        }
        onSaved={onChanged}
      >
        {(saved) => <MailboxAccessForm mailbox={mailbox} onSaved={saved} />}
      </FormDialog>
      {password ? (
        <FormDialog trigger={reconnect} onSaved={onChanged}>
          {(saved) => <MailboxForm mailbox={mailbox} onSaved={saved} />}
        </FormDialog>
      ) : (
        reconnect
      )}
      <ConfirmButton
        label={
          <>
            Remove<span className="sr-only"> {mailbox.email_address}</span>
          </>
        }
        variant="ghost"
        destructive
        title={`Remove ${mailbox.email_address}?`}
        description={
          <p>
            The mail we copied from it is deleted from Inbox Fairy. Nothing changes in the mailbox
            itself.
          </p>
        }
        confirmLabel="Remove mailbox"
        onConfirm={async () => {
          try {
            await api(`/inbox/accounts/${mailbox.id}`, { method: "DELETE" });
            toast.success("Mailbox removed.");
            onChanged();
          } catch (err) {
            toast.error(err instanceof ApiError ? err.message : "Could not remove the mailbox.");
          }
        }}
      />
    </div>
  );
}

function MailboxesPage() {
  const { currentOrg } = useAuth();
  const router = useRouter();
  const outcome = useSearchParams().get("oauth");
  const mailboxes = useApi<Mailbox[]>("/inbox/accounts");
  usePolling(mailboxes.data?.some((m) => m.status === "syncing") ?? false, mailboxes.reload, POLL_MS);
  const canConnect = can.connectMailbox(currentOrg?.role);
  const providers = useApi<Mailbox["provider"][]>(canConnect ? "/inbox/oauth/providers" : null);

  useEffect(() => {
    if (!outcome) return;
    const ok = outcome === "connected" || outcome === "reconnected";
    const text = Object.hasOwn(OUTCOMES, outcome) ? OUTCOMES[outcome] : OUTCOMES.failed;
    (ok ? toast.success : toast.error)(text, { id: "oauth-outcome" });
    router.replace("/inbox/accounts"); // so reloading the page doesn't say it again
  }, [outcome, router]);

  const connect = canConnect && (
    <div className="flex flex-wrap justify-center gap-2">
      {providers.data?.map(
        (p) =>
          SIGN_IN_LABELS[p] && (
            <FormDialog
              key={p}
              trigger={<Button variant="outline">Connect with {SIGN_IN_LABELS[p]}</Button>}
              onSaved={mailboxes.reload} // not called: the sign-in leaves the page
            >
              {() => <SignInForm provider={p} />}
            </FormDialog>
          ),
      )}
      <FormDialog
        trigger={
          <Button>
            <Plus /> Connect mailbox
          </Button>
        }
        onSaved={mailboxes.reload}
      >
        {(saved) => <MailboxForm onSaved={saved} microsoft={providers.data?.includes("microsoft")} />}
      </FormDialog>
    </div>
  );

  return (
    <>
      <PageHeader
        title="Mailboxes"
        description="Your team's mailboxes, read and answered together in the master inbox."
        actions={connect}
      />
      {mailboxes.error ? (
        <ErrorState error={mailboxes.error} onRetry={mailboxes.reload} />
      ) : !mailboxes.data ? (
        <LoadingState />
      ) : mailboxes.data.length === 0 ? (
        <EmptyState
          title="No mailboxes yet"
          description={
            connect
              ? "Connect a mailbox to read and answer its mail here."
              : "An analyst, admin or owner can connect mailboxes."
          }
          action={connect}
        />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Mailbox</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Last synced</TableHead>
                <TableHead>Connected by</TableHead>
                <TableHead className="sr-only">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {mailboxes.data.map((m) => (
                <TableRow key={m.id}>
                  <TableCell>
                    <div className="font-medium">{m.display_name ?? m.email_address}</div>
                    {m.display_name && <div className="text-xs text-muted-foreground">{m.email_address}</div>}
                    {m.sync_from && (
                      <div className="text-xs text-muted-foreground">
                        Copies mail from{" "}
                        {new Date(m.sync_from).toLocaleDateString("en-GB", {
                          day: "numeric",
                          month: "short",
                          year: "numeric",
                        })}
                      </div>
                    )}
                  </TableCell>
                  <TableCell className="max-w-xs whitespace-normal">
                    <MailboxStatusBadge status={m.status} />
                    {m.last_error && (m.status === "auth_failed" || m.status === "error") && (
                      <p className="mt-1 text-xs text-muted-foreground">{m.last_error}</p>
                    )}
                  </TableCell>
                  <TableCell className="text-muted-foreground">{formatDateTime(m.last_synced_at)}</TableCell>
                  <TableCell className="text-muted-foreground">{m.connected_by ?? "–"}</TableCell>
                  <TableCell>{m.can_manage && <MailboxActions mailbox={m} onChanged={mailboxes.reload} />}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <MailboxesPage />
    </RequireOrg>
  );
}
