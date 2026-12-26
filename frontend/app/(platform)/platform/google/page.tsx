"use client";

import { ExternalLink } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { CodeValue, CopyButton } from "@/components/common";
import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { PlatformGoogleSettings } from "@/lib/types";

const PLATFORM_GOOGLE = "/platform/google";

const mailboxes = (n: number) => `${n} Google ${n === 1 ? "mailbox is" : "mailboxes are"}`;

/** Which OAuth client Google sign-in uses now. */
function InUse({ settings }: { settings: PlatformGoogleSettings }) {
  if (!settings.client_id) {
    return (
      <p className="text-sm text-status-warning">
        Off: customers don&apos;t see Connect with Google. Gmail mailboxes can still connect with an app password.
      </p>
    );
  }
  return (
    <p className="text-sm break-words text-muted-foreground">
      In use: {settings.client_id},{" "}
      {settings.saved
        ? `saved here on ${formatDate(settings.updated_at)}.`
        : "from the server's environment (GOOGLE_OAUTH_*). A client saved here replaces it."}{" "}
      {mailboxes(settings.google_mailboxes)} connected.
    </p>
  );
}

function GoogleClientForm({
  initial,
  onSaved,
}: {
  initial: PlatformGoogleSettings;
  onSaved: (settings: PlatformGoogleSettings) => void;
}) {
  const [clientId, setClientId] = useState(initial.client_id ?? "");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const id = clientId.trim();
  // Google ties every mailbox's sign-in to the client it was made with.
  const signsOut = id !== "" && initial.client_id !== null && id !== initial.client_id && initial.google_mailboxes > 0;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const body = { client_id: id, client_secret: secret.trim() || null };
      onSaved(
        await api<PlatformGoogleSettings>(PLATFORM_GOOGLE, {
          method: "PUT",
          body,
        }),
      );
      toast.success("Google sign-in saved.");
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
      <InUse settings={initial} />
      <FormMessage error={error} />
      <Field
        label="Client ID"
        name="client_id"
        value={clientId}
        onChange={(event) => setClientId(event.target.value)}
        placeholder="1234567890-abc123.apps.googleusercontent.com"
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
        hint="Stored encrypted. It can't be shown again, only replaced. Google is asked whether it knows the client ID and secret before they're saved."
        autoComplete="off"
      />
      {signsOut && (
        <p className="text-sm text-status-warning">
          {mailboxes(initial.google_mailboxes)} signed in with the current client. With a new client ID, each must be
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
                {mailboxes(initial.google_mailboxes)} signed in with {initial.client_id}. Google accepts their sign-ins
                only from that client, so they stop syncing within an hour, and each must be reconnected from its
                Mailboxes page.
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
            title="Remove the saved Google client?"
            description={
              <p>
                {initial.environment_client
                  ? "Google sign-in goes back to the client in the server's environment (GOOGLE_OAUTH_*). If that's another client, Google mailboxes must be reconnected."
                  : "The server's environment has no Google client, so Google sign-in turns off, and Google mailboxes stop syncing until a client is saved again."}
              </p>
            }
            confirmLabel="Remove client"
            onConfirm={async () => {
              try {
                onSaved(
                  await api<PlatformGoogleSettings>(PLATFORM_GOOGLE, {
                    method: "DELETE",
                  }),
                );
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

function Console({ href, children }: { href: string; children: React.ReactNode }) {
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

/** A value to paste into Google Cloud. */
function Value({ label, value }: { label: string; value: string }) {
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

function Step({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <li className="space-y-2 pl-1 marker:font-medium marker:text-muted-foreground">
      <p className="font-medium">{title}</p>
      <div className="space-y-3 text-muted-foreground">{children}</div>
    </li>
  );
}

function SetupSteps({ settings }: { settings: PlatformGoogleSettings }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Set up in Google Cloud</CardTitle>
        <CardDescription>
          Once, in the Google Cloud project that holds Inbox Fairy&apos;s sign-in. Steps 2 to 6 are pages of{" "}
          <Console href="https://console.cloud.google.com/auth/overview">Google Auth Platform</Console>.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ol className="max-w-3xl list-decimal space-y-6 pl-5 text-sm">
          <Step title="Turn on the Gmail API">
            <p>
              Choose the project at the top of the console, open the{" "}
              <Console href="https://console.cloud.google.com/apis/library/gmail.googleapis.com">Gmail API</Console> and
              select Enable.
            </p>
          </Step>
          <Step title="Branding">
            <p>
              Enter the app name Inbox Fairy, a support email and the logo. Under App domain and Authorized domains:
            </p>
            <Value label="Home page" value={settings.app_url} />
            <Value label="Privacy policy" value={`${settings.app_url}/privacy`} />
            <Value label="Authorized domain" value={new URL(settings.app_url).hostname} />
          </Step>
          <Step title="Audience">
            <p>
              Choose External. While the app is in Testing, only the test users you add (up to 100) can sign in, and
              Google ends their sign-ins after 7 days. Select Publish app once it&apos;s verified.
            </p>
          </Step>
          <Step title="Data access">
            <p>
              Select Add or remove scopes and add this one by hand. Google calls it restricted: it reads and sends mail
              over IMAP and the Gmail API, so the app must pass Google&apos;s verification and a yearly security
              assessment before everyone can use it.
            </p>
            <Value label="Scope" value={settings.scope} />
          </Step>
          <Step title="Clients">
            <p>
              Select Create client, choose Web application, and add this under Authorized redirect URIs. Then paste the
              client ID and secret into the form above. Copy the secret while Google shows it: it may not show it again.
            </p>
            <Value label="Redirect URI" value={settings.redirect_uri} />
          </Step>
          <Step title="Verification">
            <p>
              Submit the app in Verification Center. Until it&apos;s verified, customers on Google Workspace can still
              connect if their admin trusts Inbox Fairy: the Connect mailbox dialog shows them how.
            </p>
          </Step>
        </ol>
      </CardContent>
    </Card>
  );
}

function GoogleApisPage() {
  const settings = useApi<PlatformGoogleSettings>(PLATFORM_GOOGLE);
  const [saved, setSaved] = useState<PlatformGoogleSettings | null>(null);
  const current = saved ?? settings.data;
  return (
    <>
      <PageHeader
        title="Google APIs"
        description="The OAuth client in Google Cloud that customers' Gmail and Google Workspace mailboxes sign in with."
      />
      {settings.error && !current ? (
        <ErrorState error={settings.error} onRetry={settings.reload} />
      ) : !current ? (
        <LoadingState rows={3} label="Loading Google sign-in" />
      ) : (
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>OAuth client</CardTitle>
              <CardDescription>
                Customers see Connect with Google once a client is set. They sign in on Google&apos;s own page, and
                Google asks them to allow Inbox Fairy to read and send their mail.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {/* Remounted after a save, so the form starts from what was saved. */}
              <GoogleClientForm key={JSON.stringify(current)} initial={current} onSaved={setSaved} />
            </CardContent>
          </Card>
          <SetupSteps settings={current} />
        </div>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <GoogleApisPage />
    </RequirePlatformAdmin>
  );
}
