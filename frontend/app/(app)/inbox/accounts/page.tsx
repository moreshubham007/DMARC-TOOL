"use client";

import { ArrowLeftRight, ArrowRight, Check, ExternalLink, Info, Plus } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { BrandMark, CodeValue, CopyButton } from "@/components/common";
import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { FormDialog } from "@/components/form-dialog";
import { ProviderLogo } from "@/components/inbox/provider-logos";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { MailboxStatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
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
import { SIGN_IN_WINDOW } from "@/lib/mailbox-sign-in";
import { can, ROLE_LABELS } from "@/lib/permissions";
import type { Mailbox, MailboxMember, SignInClient } from "@/lib/types";
import { cn, leaveTo } from "@/lib/utils";

const POLL_MS = 15_000; // while a first copy runs, so the status turns to Connected on its own

// How a sign-in with Google or Microsoft ended: it comes on the SIGN_IN_WINDOW channel, or as
// ?oauth=<outcome> when the whole page went. Only these texts are shown, since anyone can make a
// link with any outcome.
const OUTCOMES: Record<string, string> = {
  connected: "Mailbox connected. Its mail is being copied now.",
  reconnected: "Mailbox reconnected.",
  denied: "The sign-in was cancelled.",
  blocked:
    "Your Google Workspace admin hasn't allowed Inbox Fairy yet. Connect mailbox → Google has the steps to send them.",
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

/** Says how a sign-in with Google or Microsoft ended. */
function showOutcome(outcome: string) {
  const ok = outcome === "connected" || outcome === "reconnected";
  const text = Object.hasOwn(OUTCOMES, outcome) ? OUTCOMES[outcome] : OUTCOMES.failed;
  (ok ? toast.success : toast.error)(text, { id: "oauth-outcome" });
}

/**
 * Opens the provider's sign-in page in a window of its own, centered on this one, and returns
 * that window. Where popups are blocked, the whole page goes instead and comes back with
 * ?oauth=<outcome>.
 */
async function signIn(
  provider: Mailbox["provider"],
  accountId?: string,
  syncFrom: string | null = null,
): Promise<Window | null> {
  const [width, height] = [500, 650];
  const left = Math.round(window.screenX + (window.outerWidth - width) / 2);
  const top = Math.round(window.screenY + (window.outerHeight - height) / 2);
  // Opened before the API call, while the click still allows a popup.
  const popup = window.open("", SIGN_IN_WINDOW, `popup,width=${width},height=${height},left=${left},top=${top}`);
  try {
    const { url } = await api<{ url: string }>(`/inbox/oauth/${provider}/start`, {
      method: "POST",
      body: { account_id: accountId ?? null, sync_from: syncFrom },
    });
    if (!popup || popup.closed) {
      leaveTo(url);
      return null;
    }
    popup.location.href = url;
    popup.focus();
    return popup;
  } catch (err) {
    popup?.close();
    toast.error(err instanceof ApiError ? err.message : "Could not start the sign-in.");
    return null;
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

/** A provider's mark on a white tile, which every mark is drawn for, in light and dark themes. */
function LogoTile({ provider, className }: { provider: string; className?: string }) {
  return (
    <span
      className={cn(
        "grid shrink-0 place-items-center rounded-xl bg-white shadow-xs ring-1 ring-black/5 dark:ring-white/10",
        className,
      )}
    >
      <ProviderLogo provider={provider} className="size-[55%]" />
    </span>
  );
}

/** The top of the dialog's right side: the provider joined to Inbox Fairy, then what to do. */
function PanelHeader({ provider, title, children }: { provider: string; title: string; children: React.ReactNode }) {
  const dashes = <span className="w-6 border-t-2 border-dashed border-muted-foreground/30 sm:w-10" />;
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2" aria-hidden>
        <LogoTile provider={provider} className="size-11" />
        {dashes}
        <span className="grid size-7 place-items-center rounded-full border bg-background text-muted-foreground">
          <ArrowLeftRight className="size-3.5" />
        </span>
        {dashes}
        <BrandMark className="size-11 rounded-xl" />
      </div>
      <div className="space-y-1">
        <h3 className="font-heading text-base font-medium">{title}</h3>
        <p className="text-sm text-muted-foreground">{children}</p>
      </div>
    </div>
  );
}

/** Cancel, then the given action, at the bottom of the dialog's right side. */
function PanelButtons({ children }: { children?: React.ReactNode }) {
  return (
    <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
      <DialogClose asChild>
        <Button type="button" variant="outline">
          {children ? "Cancel" : "Close"}
        </Button>
      </DialogClose>
      {children}
    </div>
  );
}

const SIGN_IN_MAILBOXES = {
  google: "Gmail and Google Workspace mailboxes.",
  microsoft: "Outlook and Microsoft 365 mailboxes of work or school accounts.", // the API signs in at /organizations
};

/** Asks which mail to copy, then opens the provider's sign-in page in a window of its own. */
function SignInForm({ provider, onSaved }: { provider: "google" | "microsoft"; onSaved: () => void }) {
  const [start, setStart] = useState("history");
  const [popup, setPopup] = useState<Window | null>(null);
  const label = SIGN_IN_LABELS[provider];

  useEffect(() => {
    const channel = new BroadcastChannel(SIGN_IN_WINDOW);
    channel.onmessage = ({ data }: MessageEvent) => {
      if (data === "connected") onSaved(); // closes the dialog
    };
    return () => channel.close();
  }, [onSaved]);

  useEffect(() => {
    if (!popup) return;
    const timer = setInterval(() => {
      if (popup.closed) setPopup(null); // signed in, or given up
    }, 500);
    return () => clearInterval(timer);
  }, [popup]);

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void signIn(provider, undefined, syncFrom(start, new FormData(event.currentTarget))).then(setPopup);
      }}
      className="space-y-5"
    >
      <PanelHeader provider={provider} title={`Sign in with ${label}`}>
        For {SIGN_IN_MAILBOXES[provider]}
      </PanelHeader>
      <ul className="space-y-2 text-sm">
        {[
          `You sign in on ${label}'s own page, so Inbox Fairy never sees your password.`,
          "Its mail is copied here and kept up to date.",
          "Replies and new mail go out from the mailbox itself.",
        ].map((text) => (
          <li key={text} className="flex gap-2">
            <Check className="mt-0.5 size-4 shrink-0 text-status-good" aria-hidden />
            {text}
          </li>
        ))}
      </ul>
      <SyncStartField value={start} onChange={setStart} />
      {popup && (
        <p role="status" className="text-sm text-muted-foreground">
          Finish signing in in the {label} window.
        </p>
      )}
      <PanelButtons>
        <Button type="submit">
          Continue to {label} <ArrowRight />
        </Button>
      </PanelButtons>
    </form>
  );
}

// What an organization's admin does so its people can connect their mailboxes, where only the
// admin may allow apps. Step `at` gives what the admin needs from Inbox Fairy, copied with the steps.
const ADMIN_STEPS: Record<
  "google" | "microsoft",
  {
    summary: string;
    intro: string;
    heading: string; // first line of the copied steps
    steps: string[];
    at: number;
    detail: (client: SignInClient) => string | null;
    copy: string;
    link?: string; // the detail is a link, shown as this text
    after: string;
  }
> = {
  // Google blocks apps their admin hasn't trusted when the organization allows only those.
  google: {
    summary: "Using Google Workspace? Your admin may need to allow Inbox Fairy",
    intro: "If Google says your organization's admin hasn't allowed Inbox Fairy, send them these steps.",
    heading: "To let our Google Workspace mailboxes connect to Inbox Fairy:",
    steps: [
      "Sign in to the Google Admin console (admin.google.com) as a super admin.",
      "Go to Security → Access and data control → API controls, and select Manage Third-Party App Access.",
      "Select Configure new app, search for Inbox Fairy's client ID, and select Inbox Fairy:",
      "Choose who it applies to: everyone, or the organizational units whose mailboxes will be connected. Then select Trusted, and Finish.",
      "Check that IMAP is on, under Apps → Google Workspace → Gmail → End User Access → POP and IMAP access. If only some mail clients are allowed there, add the same client ID to them.",
    ],
    at: 2,
    detail: (client) => client.client_id,
    copy: "Copy client ID",
    after: "Changes usually apply within minutes, and can take up to 24 hours.",
  },
  // Microsoft asks for an admin's approval where people may not allow apps themselves.
  microsoft: {
    summary: "Using Microsoft 365 at work? Your admin may need to approve Inbox Fairy",
    intro: "If Microsoft says you need an admin's approval, send your Microsoft 365 admin these steps.",
    heading: "To let our Microsoft 365 mailboxes connect to Inbox Fairy:",
    steps: [
      "Open this link, signed in as an admin who can approve apps, such as a Global Administrator or Cloud Application Administrator. Check the permissions Inbox Fairy asks for, then select Accept:",
      "Check that IMAP is on for each mailbox to connect: in the Exchange admin center (admin.exchange.microsoft.com), go to Recipients → Mailboxes, select the mailbox, select Manage email apps settings, and turn on IMAP.",
    ],
    at: 0,
    detail: (client) => client.admin_consent_url,
    copy: "Copy link",
    link: "Microsoft's approval page",
    after: "The approval covers everyone in the organization.",
  },
};

/** The steps above, with what the admin needs from Inbox Fairy, to read here or copy to the admin. */
function AdminSteps({ provider }: { provider: "google" | "microsoft" }) {
  const { summary, intro, heading, steps, at, detail, copy, link, after } = ADMIN_STEPS[provider];
  const [open, setOpen] = useState(false);
  const client = useApi<SignInClient>(open ? `/inbox/oauth/${provider}/client` : null);
  const value = client.data ? detail(client.data) : null;
  const text = [heading, ...steps.map((step, i) => `${i + 1}. ${step}${i === at && value ? ` ${value}` : ""}`), after].join(
    "\n",
  );
  return (
    <details
      onToggle={(event) => setOpen(event.currentTarget.open)}
      className="mt-4 rounded-lg border bg-background p-3 text-sm"
    >
      <summary className="cursor-pointer font-medium">{summary}</summary>
      <div className="mt-3 space-y-3">
        <p className="text-muted-foreground">{intro}</p>
        <ol className="list-decimal space-y-2 pl-5">
          {steps.map((step, i) => (
            <li key={step} className="space-y-2">
              <p>{step}</p>
              {i === at && value && (
                <div className="flex items-center gap-2">
                  <div className="min-w-0 flex-1">
                    {link ? (
                      <a
                        href={value}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-medium underline underline-offset-3"
                      >
                        {link}
                        <ExternalLink className="size-3.5" aria-hidden />
                      </a>
                    ) : (
                      <CodeValue value={value} />
                    )}
                  </div>
                  <CopyButton value={value} label={copy} />
                </div>
              )}
            </li>
          ))}
        </ol>
        <p className="text-muted-foreground">{after}</p>
        <CopyButton value={text} label="Copy these steps" />
      </div>
    </details>
  );
}

// Outlook and Microsoft 365 are left out on purpose: Microsoft turned off password sign-in
// for IMAP, so they need Microsoft sign-in.
const PRESETS: Record<
  string,
  { label: string; imap: string; smtp: string; smtpPort: number; help: string; link?: string }
> = {
  gmail: {
    label: "Gmail",
    imap: "imap.gmail.com",
    smtp: "smtp.gmail.com",
    smtpPort: 465,
    help: "Use an app password: turn on 2-Step Verification, then create one under App passwords in your Google Account.",
    link: "https://myaccount.google.com/apppasswords",
  },
  yahoo: {
    label: "Yahoo Mail",
    imap: "imap.mail.yahoo.com",
    smtp: "smtp.mail.yahoo.com",
    smtpPort: 465,
    help: "Use an app password, created in the security settings of your Yahoo account.",
    link: "https://login.yahoo.com/account/security",
  },
  zoho: {
    label: "Zoho Mail",
    imap: "imappro.zoho.com",
    smtp: "smtppro.zoho.com",
    smtpPort: 465,
    help: "Turn on IMAP access in Zoho Mail's settings. With two-factor sign-in, use an app-specific password. For a personal Zoho account, choose Other with imap.zoho.com and smtp.zoho.com.",
  },
  zoho_in: {
    label: "Zoho Mail",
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
    link: "https://account.apple.com",
  },
  fastmail: {
    label: "Fastmail",
    imap: "imap.fastmail.com",
    smtp: "smtp.fastmail.com",
    smtpPort: 465,
    help: "Use an app password, created in Fastmail's settings.",
  },
  hostinger: {
    label: "Hostinger Email",
    imap: "imap.hostinger.com",
    smtp: "smtp.hostinger.com",
    smtpPort: 465,
    help: "Use the mailbox's password.",
  },
  namecheap: {
    label: "Namecheap Private Email",
    imap: "mail.privateemail.com",
    smtp: "mail.privateemail.com",
    smtpPort: 465,
    help: "Use the mailbox's password.",
  },
  gmx: {
    label: "GMX Mail",
    imap: "imap.gmx.com",
    smtp: "mail.gmx.com",
    smtpPort: 587,
    help: "Allow access by mail apps under POP3 & IMAP in GMX's settings. For a gmx.net or gmx.de address, choose Other with imap.gmx.net and mail.gmx.net.",
  },
};

/**
 * Connects a mailbox with the servers of `preset` (or typed ones for "other"), or signs
 * `mailbox` in again with a new password when given.
 */
function MailboxForm({
  mailbox,
  preset: initialPreset = "other",
  onSaved,
}: {
  mailbox?: Mailbox;
  preset?: string;
  onSaved: () => void;
}) {
  const [preset, setPreset] = useState(initialPreset); // changes only between Zoho's data centres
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

  const action = (
    <Button type="submit" disabled={busy}>
      {busy ? "Checking sign-in…" : mailbox ? "Reconnect" : "Connect"}
    </Button>
  );
  return (
    <form onSubmit={submit} className="space-y-4">
      {mailbox ? (
        <DialogHeader>
          <DialogTitle>Reconnect {mailbox.email_address}</DialogTitle>
          <DialogDescription>
            Enter the mailbox&apos;s current password. We check that it signs in before saving it.
          </DialogDescription>
        </DialogHeader>
      ) : (
        <PanelHeader
          provider={preset.startsWith("zoho") ? "zoho" : preset === "gmail" ? "google" : preset}
          title={chosen?.label ?? "Any other mailbox"}
        >
          {chosen
            ? "Signs in over IMAP to copy its mail, and over SMTP to send replies."
            : "Enter the IMAP and SMTP servers from your provider's settings for mail apps."}
        </PanelHeader>
      )}
      {!mailbox && chosen && (
        <div className="flex gap-2.5 rounded-lg border bg-background p-3 text-xs text-muted-foreground">
          <Info className="mt-px size-4 shrink-0 text-primary" aria-hidden />
          <p>
            {chosen.help}{" "}
            {chosen.link && (
              <a
                href={chosen.link}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-0.5 font-medium whitespace-nowrap text-foreground underline underline-offset-3"
              >
                Open the settings <ExternalLink className="size-3" aria-hidden />
              </a>
            )}
          </p>
        </div>
      )}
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
        </>
      )}
      {preset.startsWith("zoho") && (
        <div className="space-y-1.5">
          <Label htmlFor="zoho-region">Data centre</Label>
          <Select value={preset} onValueChange={setPreset}>
            <SelectTrigger id="zoho-region" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="zoho">Global (zoho.com)</SelectItem>
              <SelectItem value="zoho_in">India (zoho.in)</SelectItem>
            </SelectContent>
          </Select>
        </div>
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
        hint={
          chosen
            ? "Stored encrypted, and used only to sign in to this mailbox."
            : "The mailbox's password, or an app password if your provider uses them."
        }
      />
      {mailbox ? (
        <DialogFooter>
          <DialogClose asChild>
            <Button type="button" variant="outline">
              Cancel
            </Button>
          </DialogClose>
          {action}
        </DialogFooter>
      ) : (
        <>
          <SyncStartField value={start} onChange={setStart} />
          <PanelButtons>{action}</PanelButtons>
        </>
      )}
    </form>
  );
}

// The password providers, in the order shown, with the short names that fit their tiles.
const PASSWORD_TILES = [
  ["zoho", "Zoho Mail"],
  ["godaddy", "GoDaddy"],
  ["yahoo", "Yahoo Mail"],
  ["icloud", "iCloud Mail"],
  ["fastmail", "Fastmail"],
  ["hostinger", "Hostinger"],
  ["namecheap", "Namecheap"],
  ["gmx", "GMX"],
  ["other", "Other"],
];

/**
 * Connect a mailbox: providers to choose from on the left, and on the right how the chosen one
 * connects, by signing in with Google or Microsoft (when `available` on this server) or with a
 * password. Gmail falls back to an app password without Google sign-in.
 */
function ConnectMailbox({ available, onSaved }: { available: Mailbox["provider"][]; onSaved: () => void }) {
  const [choice, setChoice] = useState("google"); // a tile, or "gmail": Google with an app password
  const panel = useRef<HTMLDivElement>(null);
  const google = available.includes("google");
  const tile = choice === "gmail" ? "google" : choice;

  function choose(key: string) {
    setChoice(key);
    // On phones the details are below the tiles: bring them up once they've changed.
    requestAnimationFrame(() => panel.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  }

  const option = (key: string, name: string, caption?: React.ReactNode) => (
    <label
      key={key}
      className={cn(
        "group relative flex cursor-pointer rounded-xl border bg-card transition-colors hover:border-foreground/20 hover:bg-accent/40",
        "has-[:checked]:border-primary has-[:checked]:bg-primary/5 has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50",
        caption ? "items-center gap-3 p-3" : "flex-col items-center gap-2 px-1 py-3 text-center",
      )}
    >
      <input
        type="radio"
        name="mailbox-provider"
        value={key}
        checked={tile === key}
        onChange={() => choose(key)}
        className="sr-only"
      />
      <LogoTile provider={key} className={caption ? "size-10" : "size-9"} />
      {caption ? (
        <span className="min-w-0 pr-4">
          <span className="block text-sm font-medium">{name}</span>
          <span className="block text-xs text-muted-foreground">{caption}</span>
        </span>
      ) : (
        <span className="text-xs leading-tight font-medium">{name}</span>
      )}
      <span className="absolute top-1.5 right-1.5 hidden size-4 place-items-center rounded-full bg-primary text-primary-foreground group-has-[:checked]:grid">
        <Check className="size-3" strokeWidth={3} aria-hidden />
      </span>
    </label>
  );

  let details: React.ReactNode;
  if (choice === "google" && google) {
    details = (
      <>
        <SignInForm provider="google" onSaved={onSaved} />
        <AdminSteps provider="google" />
        <p className="mt-4 text-center text-xs text-muted-foreground">
          Is Google sign-in blocked for this mailbox?{" "}
          <button
            type="button"
            onClick={() => choose("gmail")}
            className="font-medium text-foreground underline underline-offset-3"
          >
            Use an app password
          </button>
        </p>
      </>
    );
  } else if (choice === "microsoft") {
    details = available.includes("microsoft") ? (
      <>
        <SignInForm provider="microsoft" onSaved={onSaved} />
        <AdminSteps provider="microsoft" />
      </>
    ) : (
      <div className="space-y-5">
        <PanelHeader provider="microsoft" title="Microsoft sign-in isn't set up yet">
          Outlook and Microsoft 365 mailboxes connect only by signing in with Microsoft, since
          Microsoft turned off password sign-in for mail apps. It needs setting up on this server
          first.
        </PanelHeader>
        <PanelButtons />
      </div>
    );
  } else {
    details = (
      <>
        <MailboxForm key={choice} preset={tile === "google" ? "gmail" : choice} onSaved={onSaved} />
        {choice === "gmail" && google && (
          <p className="mt-4 text-center text-xs text-muted-foreground">
            <button
              type="button"
              onClick={() => choose("google")}
              className="font-medium text-foreground underline underline-offset-3"
            >
              Sign in with Google instead
            </button>
          </p>
        )}
      </>
    );
  }

  return (
    <div className="grid md:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <div className="space-y-5 p-6">
        <DialogHeader>
          <DialogTitle className="text-lg">Connect a mailbox</DialogTitle>
          <DialogDescription>
            Choose where the mailbox is hosted. Its mail is copied here to read and answer with your team.
          </DialogDescription>
        </DialogHeader>
        <fieldset>
          <legend className="mb-2 text-xs font-medium text-muted-foreground">Sign in with your account</legend>
          <div className="grid gap-2">
            {option("google", "Google", "Gmail and Google Workspace")}
            {option(
              "microsoft",
              "Microsoft",
              <>
                Outlook and Microsoft 365
                {!available.includes("microsoft") && (
                  <Badge variant="secondary" className="ml-1.5 align-middle">
                    Not set up
                  </Badge>
                )}
              </>,
            )}
          </div>
        </fieldset>
        <fieldset>
          <legend className="mb-2 text-xs font-medium text-muted-foreground">Or connect with a password</legend>
          <div className="grid grid-cols-3 gap-2">{PASSWORD_TILES.map(([key, name]) => option(key, name))}</div>
        </fieldset>
      </div>
      <div ref={panel} className="scroll-m-4 border-t bg-muted/40 p-6 md:border-t-0 md:border-l">
        {details}
      </div>
    </div>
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
            The mail we copied from it is deleted from Inbox Fairy, and email scheduled to go out from it
            isn&apos;t sent. Nothing changes in the mailbox itself.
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
  const reload = mailboxes.reload;
  usePolling(mailboxes.data?.some((m) => m.status === "syncing") ?? false, reload, POLL_MS);
  const canConnect = can.connectMailbox(currentOrg?.role);
  const providers = useApi<Mailbox["provider"][]>(canConnect ? "/inbox/oauth/providers" : null);

  useEffect(() => {
    if (!outcome) return;
    showOutcome(outcome);
    router.replace("/inbox/accounts"); // so reloading the page doesn't say it again
  }, [outcome, router]);

  useEffect(() => {
    const channel = new BroadcastChannel(SIGN_IN_WINDOW); // a sign-in in its own window ended
    channel.onmessage = ({ data }: MessageEvent) => {
      showOutcome(String(data));
      reload();
    };
    return () => channel.close();
  }, [reload]);

  const connect = canConnect && (
    <FormDialog
      trigger={
        <Button>
          <Plus /> Connect mailbox
        </Button>
      }
      onSaved={reload}
      className="p-0 sm:max-w-4xl"
    >
      {(saved) => <ConnectMailbox available={providers.data ?? []} onSaved={saved} />}
    </FormDialog>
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
