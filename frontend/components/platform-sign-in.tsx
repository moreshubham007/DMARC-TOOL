"use client";

import { ExternalLink } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { CodeValue, CopyButton } from "@/components/common";
import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { PlatformSignInSettings } from "@/lib/types";

// The OAuth client customers' mailboxes sign in with, for each provider.
const PROVIDERS = {
  google: {
    label: "Google",
    environment: "GOOGLE_OAUTH_*",
    title: "Google APIs",
    description: "The OAuth client in Google Cloud that customers' Gmail and Google Workspace mailboxes sign in with.",
    card: "OAuth client",
    about:
      "Customers see Connect with Google once a client is set. They sign in on Google's own page, and Google asks them to allow Inbox Fairy to read and send their mail.",
    off: "Gmail mailboxes can still connect with an app password.",
    idLabel: "Client ID",
    idPlaceholder: "1234567890-abc123.apps.googleusercontent.com",
    check: "Google is asked whether it knows the client ID and secret before they're saved.",
  },
  microsoft: {
    label: "Microsoft",
    environment: "MICROSOFT_OAUTH_*",
    title: "Microsoft Entra",
    description:
      "The app registered in Microsoft Entra that customers' Outlook and Microsoft 365 mailboxes sign in with.",
    card: "App registration",
    about:
      "Customers see Connect with Microsoft once an app is set. They sign in on Microsoft's own page, and Microsoft asks them, or their organization's admin, to allow Inbox Fairy to read and send their mail.",
    off: "Outlook and Microsoft 365 mailboxes can't connect without it.",
    idLabel: "Application (client) ID",
    idPlaceholder: "00000000-0000-0000-0000-000000000000",
    check: "Paste the secret's Value, not its Secret ID: Microsoft is asked whether it accepts it before it's saved.",
  },
};

type Provider = keyof typeof PROVIDERS;

const mailboxes = (provider: Provider, n: number) =>
  `${n} ${PROVIDERS[provider].label} ${n === 1 ? "mailbox is" : "mailboxes are"}`;

/** Which OAuth client the provider's sign-in uses now. */
function InUse({ provider, settings }: { provider: Provider; settings: PlatformSignInSettings }) {
  const { label, environment, off } = PROVIDERS[provider];
  if (!settings.client_id) {
    return (
      <p className="text-sm text-status-warning">
        Off: customers don&apos;t see Connect with {label}. {off}
      </p>
    );
  }
  return (
    <p className="text-sm break-words text-muted-foreground">
      In use: {settings.client_id},{" "}
      {settings.saved
        ? `saved here on ${formatDate(settings.updated_at)}.`
        : `from the server's environment (${environment}). A client saved here replaces it.`}{" "}
      {mailboxes(provider, settings.mailboxes)} connected.
    </p>
  );
}

function ClientForm({
  provider,
  initial,
  onSaved,
}: {
  provider: Provider;
  initial: PlatformSignInSettings;
  onSaved: (settings: PlatformSignInSettings) => void;
}) {
  const { label, environment, idLabel, idPlaceholder, check } = PROVIDERS[provider];
  const url = `/platform/sign-in/${provider}`;
  const [clientId, setClientId] = useState(initial.client_id ?? "");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const id = clientId.trim();
  // Google and Microsoft tie every mailbox's sign-in to the client it was made with.
  const signsOut = id !== "" && initial.client_id !== null && id !== initial.client_id && initial.mailboxes > 0;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const body = { client_id: id, client_secret: secret.trim() || null };
      onSaved(await api<PlatformSignInSettings>(url, { method: "PUT", body }));
      toast.success(`${label} sign-in saved.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Saving failed.");
    } finally {
      setBusy(false); // an unchanged save doesn't remount the form
    }
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (!signsOut) void save(); // otherwise only after confirming
      }}
      className="max-w-xl space-y-4"
      noValidate
    >
      <InUse provider={provider} settings={initial} />
      <FormMessage error={error} />
      <Field
        label={idLabel}
        name="client_id"
        value={clientId}
        onChange={(event) => setClientId(event.target.value)}
        placeholder={idPlaceholder}
        autoComplete="off"
        required
      />
      <Field
        label="Client secret"
        name="client_secret"
        type="password"
        value={secret}
        onChange={(event) => setSecret(event.target.value)}
        placeholder={
          initial.saved && id === initial.client_id ? "Saved. Leave empty to keep it." : "Paste the client secret"
        }
        hint={`Stored encrypted. It can't be shown again, only replaced. ${check}`}
        autoComplete="off"
      />
      {signsOut && (
        <p className="text-sm text-status-warning">
          {mailboxes(provider, initial.mailboxes)} signed in with the current client. With a new client ID, each must be
          reconnected.
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {signsOut ? (
          <ConfirmButton
            label="Save"
            title="Change the OAuth client?"
            description={
              <p>
                {mailboxes(provider, initial.mailboxes)} signed in with {initial.client_id}. {label} accepts their
                sign-ins only from that client, so they stop syncing within an hour, and each must be reconnected from
                its Mailboxes page.
              </p>
            }
            confirmLabel="Change client"
            onConfirm={save}
          />
        ) : (
          <Button type="submit" disabled={busy || !id}>
            {busy ? "Saving…" : "Save"}
          </Button>
        )}
        {initial.saved && (
          <ConfirmButton
            label="Remove saved client"
            variant="ghost"
            destructive
            title={`Remove the saved ${label} client?`}
            description={
              <p>
                {initial.environment_client
                  ? `${label} sign-in goes back to the client in the server's environment (${environment}). If that's another client, ${label} mailboxes must be reconnected.`
                  : `The server's environment has no ${label} client, so ${label} sign-in turns off, and ${label} mailboxes stop syncing until a client is saved again.`}
              </p>
            }
            confirmLabel="Remove client"
            onConfirm={async () => {
              try {
                onSaved(await api<PlatformSignInSettings>(url, { method: "DELETE" }));
                toast.success("Saved client removed.");
              } catch (err) {
                toast.error(err instanceof ApiError ? err.message : "Could not remove the client.");
              }
            }}
          />
        )}
      </div>
    </form>
  );
}

/** A link to the provider's console, in a new tab. */
export function Console({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="inline-flex items-center gap-1 font-medium text-foreground underline underline-offset-3"
    >
      {children}
      <ExternalLink className="size-3.5" aria-hidden />
    </a>
  );
}

/** A value to paste into the provider's console. */
export function Value({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-1">
      <p className="text-xs font-medium text-muted-foreground">{label}</p>
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <CodeValue value={value} />
        </div>
        <CopyButton value={value} label={`Copy ${label[0].toLowerCase()}${label.slice(1)}`} />
      </div>
    </div>
  );
}

export function Step({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <li className="space-y-2 pl-1 marker:font-medium marker:text-muted-foreground">
      <p className="font-medium">{title}</p>
      <div className="space-y-3 text-muted-foreground">{children}</div>
    </li>
  );
}

/** The numbered steps to set the client up in the provider's console. */
export function SetupSteps({
  title,
  description,
  children,
}: {
  title: string;
  description: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <ol className="max-w-3xl list-decimal space-y-6 pl-5 text-sm">{children}</ol>
      </CardContent>
    </Card>
  );
}

/** A platform admin page for one provider's OAuth client: the form, then how to set it up. */
export function SignInClientPage({
  provider,
  steps,
}: {
  provider: Provider;
  steps: (settings: PlatformSignInSettings) => React.ReactNode;
}) {
  const { label, title, description, card, about } = PROVIDERS[provider];
  const settings = useApi<PlatformSignInSettings>(`/platform/sign-in/${provider}`);
  const [saved, setSaved] = useState<PlatformSignInSettings | null>(null);
  const current = saved ?? settings.data;
  return (
    <>
      <PageHeader title={title} description={description} />
      {settings.error && !current ? (
        <ErrorState error={settings.error} onRetry={settings.reload} />
      ) : !current ? (
        <LoadingState rows={3} label={`Loading ${label} sign-in`} />
      ) : (
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>{card}</CardTitle>
              <CardDescription>{about}</CardDescription>
            </CardHeader>
            <CardContent>
              {/* Remounted after a save, so the form starts from what was saved. */}
              <ClientForm key={JSON.stringify(current)} provider={provider} initial={current} onSaved={setSaved} />
            </CardContent>
          </Card>
          {steps(current)}
        </div>
      )}
    </>
  );
}
