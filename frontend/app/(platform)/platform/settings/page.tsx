"use client";

import { ChevronRight } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { CodeValue } from "@/components/common";
import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { ProviderLogo } from "@/components/inbox/provider-logos";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { AI_LABELS, AI_PROVIDERS, DEFAULT_AI_MODEL, formatDate } from "@/lib/format";
import type { AiProvider, AiTestResult, PlatformAiSettings, ReportingAddressSettings } from "@/lib/types";

const PLATFORM_AI = "/platform/ai";

function ReportingAddressCard({ data, onSaved }: { data: ReportingAddressSettings; onSaved: () => void }) {
  const [address, setAddress] = useState("");
  const [error, setError] = useState<string | null>(null);
  const next = address.trim().toLowerCase() || "the new address";
  const nextDomain = next.split("@")[1] || "<domain>";

  return (
    <Card>
      <CardHeader>
        <CardTitle>Reporting address</CardTitle>
        <CardDescription>
          The one address every customer publishes in rua=. Each organization&apos;s domain setup page shows it
          in the DMARC and SMTP TLS records.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Current address</p>
          <CodeValue value={data.current} />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="reporting-address">New address</Label>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              id="reporting-address"
              type="email"
              autoComplete="off"
              maxLength={320}
              placeholder="reports@example.com"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="max-w-sm"
            />
            <ConfirmButton
              label="Change address"
              title={`Change the reporting address to ${next}?`}
              description={
                <>
                  <p>Every organization&apos;s setup page shows the new address right away.</p>
                  <p>
                    Before you confirm, make sure mail to {next} reaches the reports mailbox (the IMAP settings
                    on the server). If the part after @ changes, also publish a TXT record at
                    *._report._dmarc.{nextDomain} with the value v=DMARC1, or receivers will not send reports
                    to it.
                  </p>
                  <p>
                    {data.current} and every earlier address stay accepted, and domains that publish them stay
                    verified, so reports keep arriving while customers update their DNS. Post an update to
                    tell them.
                  </p>
                </>
              }
              confirmLabel="Change address"
              onConfirm={async () => {
                setError(null);
                try {
                  await api("/platform/reporting-address", { method: "PUT", body: { address } });
                  toast.success("Reporting address changed.");
                  setAddress("");
                  onSaved();
                } catch (err) {
                  setError(err instanceof ApiError ? err.message : "Could not change the address.");
                }
              }}
            />
          </div>
          <FormMessage error={error} />
        </div>

        <div className="space-y-1.5">
          <p className="text-sm font-medium">Earlier addresses, still accepted</p>
          {data.previous.length === 0 ? (
            <p className="text-sm text-muted-foreground">None. The address has not been changed.</p>
          ) : (
            <ul className="space-y-1 text-sm">
              {data.previous.map((a) => (
                <li key={a} className="font-mono">
                  {a}
                </li>
              ))}
            </ul>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

/** Which key Inbox Fairy AI uses now. */
function InUse({ settings }: { settings: PlatformAiSettings }) {
  if (!settings.provider) {
    return (
      <p className="text-sm text-status-warning">
        Not set up: organizations can only use AI with their own API keys.
      </p>
    );
  }
  return (
    <p className="text-sm text-muted-foreground">
      In use: {AI_PROVIDERS[settings.provider]}, model {settings.model},{" "}
      {settings.saved
        ? `saved here on ${formatDate(settings.updated_at)}.`
        : "from the server's environment (AI_PLATFORM_*). A key saved here replaces it."}
    </p>
  );
}

function PlatformAiForm({
  initial,
  onSaved,
}: {
  initial: PlatformAiSettings;
  onSaved: (settings: PlatformAiSettings) => void;
}) {
  const [provider, setProvider] = useState<AiProvider>(initial.provider ?? "anthropic");
  const [model, setModel] = useState(initial.model ?? DEFAULT_AI_MODEL.anthropic ?? "");
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState<"save" | "test" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tested, setTested] = useState<AiTestResult | null>(null);
  const keySaved = initial.saved && provider === initial.provider;
  const body = { provider, model: model.trim(), api_key: apiKey.trim() || null };

  function pickProvider(value: AiProvider) {
    setProvider(value);
    setModel(value === initial.provider ? (initial.model ?? "") : (DEFAULT_AI_MODEL[value] ?? ""));
    setTested(null);
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy("save");
    setError(null);
    try {
      onSaved(await api<PlatformAiSettings>(PLATFORM_AI, { method: "PUT", body }));
      toast.success("Inbox Fairy AI saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Saving failed.");
    } finally {
      setBusy(null); // an unchanged save doesn't remount the form
    }
  }

  async function test() {
    setBusy("test");
    setError(null);
    setTested(null);
    try {
      setTested(await api<AiTestResult>(`${PLATFORM_AI}/test`, { method: "POST", body }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The test failed.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <form onSubmit={save} className="max-w-xl space-y-4" noValidate>
      <InUse settings={initial} />
      <FormMessage error={error} />
      <div className="space-y-1.5">
        <Label htmlFor="platform-ai-provider">Provider</Label>
        <Select value={provider} onValueChange={(value) => pickProvider(value as AiProvider)}>
          <SelectTrigger id="platform-ai-provider" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(Object.keys(AI_PROVIDERS) as AiProvider[]).map((key) => (
              <SelectItem key={key} value={key}>
                {AI_PROVIDERS[key]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">
          These providers don&apos;t train on data sent through their API.
        </p>
      </div>
      <Field
        label="Model"
        name="model"
        value={model}
        onChange={(event) => setModel(event.target.value)}
        hint="The model name exactly as the provider writes it."
        autoComplete="off"
        required
      />
      <Field
        label="API key"
        name="api_key"
        type="password"
        value={apiKey}
        onChange={(event) => setApiKey(event.target.value)}
        placeholder={keySaved ? "Saved. Leave empty to keep it." : "Paste the API key"}
        hint="Stored encrypted. It can't be shown again, only replaced. It's tried on a sample email before it's saved."
        autoComplete="off"
      />
      {tested && (
        <p role="status" className="rounded-md bg-muted p-3 text-sm">
          It works. Sample summary: {tested.summary} ({AI_LABELS[tested.label]})
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={busy !== null || !model.trim()}>
          {busy === "save" ? "Saving…" : "Save"}
        </Button>
        <Button type="button" variant="outline" disabled={busy !== null || !model.trim()} onClick={() => void test()}>
          {busy === "test" ? "Testing…" : "Test"}
        </Button>
        {initial.saved && (
          <ConfirmButton
            label="Remove saved key"
            variant="ghost"
            destructive
            title="Remove the saved Inbox Fairy AI key?"
            description={
              <p>
                {initial.environment_key
                  ? "Inbox Fairy AI goes back to the key in the server's environment (AI_PLATFORM_*)."
                  : "The server's environment has no key, so organizations using Inbox Fairy AI get no summaries until a key is saved again."}
              </p>
            }
            confirmLabel="Remove key"
            onConfirm={async () => {
              try {
                onSaved(await api<PlatformAiSettings>(PLATFORM_AI, { method: "DELETE" }));
                toast.success("Saved key removed.");
              } catch (err) {
                toast.error(err instanceof ApiError ? err.message : "Could not remove the key.");
              }
            }}
          />
        )}
      </div>
    </form>
  );
}

function InboxFairyAiCard() {
  const settings = useApi<PlatformAiSettings>(PLATFORM_AI);
  const [saved, setSaved] = useState<PlatformAiSettings | null>(null);
  const current = saved ?? settings.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Inbox Fairy AI</CardTitle>
        <CardDescription>
          The AI key that summarizes replies for organizations that choose Inbox Fairy AI in their AI
          settings. Each summary counts toward the organization&apos;s monthly plan limit, and the provider
          bills Inbox Fairy.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {settings.error && !current ? (
          <ErrorState error={settings.error} onRetry={settings.reload} />
        ) : !current ? (
          <LoadingState rows={3} label="Loading Inbox Fairy AI" />
        ) : (
          // Remounted after a save, so the form starts from what was saved.
          <PlatformAiForm key={JSON.stringify(current)} initial={current} onSaved={setSaved} />
        )}
      </CardContent>
    </Card>
  );
}

// Pages of their own, for their setup steps.
const SIGN_IN_PAGES = [
  {
    provider: "google",
    title: "Google APIs",
    text: "The OAuth client Gmail and Google Workspace mailboxes sign in with.",
  },
  {
    provider: "microsoft",
    title: "Microsoft Entra",
    text: "The app Outlook and Microsoft 365 mailboxes sign in with.",
  },
];

function MailboxSignInCard() {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Mailbox sign-in</CardTitle>
        <CardDescription>
          The Google and Microsoft apps customers&apos; mailboxes sign in with, and how to set them up.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 sm:grid-cols-2">
        {SIGN_IN_PAGES.map(({ provider, title, text }) => (
          <Link
            key={provider}
            href={`/platform/settings/${provider}`}
            className="flex items-center gap-3 rounded-lg border p-3 transition-colors hover:bg-muted"
          >
            <ProviderLogo provider={provider} className="size-6 shrink-0" />
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">{title}</span>
              <span className="block text-xs text-muted-foreground">{text}</span>
            </span>
            <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          </Link>
        ))}
      </CardContent>
    </Card>
  );
}

function PlatformSettingsPage() {
  const settings = useApi<ReportingAddressSettings>("/platform/reporting-address");
  return (
    <>
      <PageHeader title="Settings" description="Platform-wide settings that apply to every organization." />
      <div className="space-y-6">
        {settings.error ? (
          <ErrorState error={settings.error} onRetry={settings.reload} />
        ) : !settings.data ? (
          <LoadingState rows={3} />
        ) : (
          <ReportingAddressCard data={settings.data} onSaved={settings.reload} />
        )}
        <InboxFairyAiCard />
        <MailboxSignInCard />
      </div>
    </>
  );
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <PlatformSettingsPage />
    </RequirePlatformAdmin>
  );
}
