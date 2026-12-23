"use client";

import { useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { Field, FormMessage } from "@/components/form";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { AI_LABELS, formatDate } from "@/lib/format";
import { can } from "@/lib/permissions";
import type { AiMode, AiProvider, AiSettings, AiTestResult } from "@/lib/types";

const AI_SETTINGS = "/organizations/current/ai-settings";
type Choice = "off" | AiMode;
const CHOICES: Record<Choice, string> = {
  off: "Off",
  platform: "Inbox Fairy AI",
  own: "Your own API key",
};
// Each one's API terms say it doesn't train on data sent through its API.
const PROVIDERS: Record<AiProvider, string> = {
  anthropic: "Anthropic (Claude)",
  openai: "OpenAI",
  xai: "xAI (Grok)",
  groq: "Groq",
};
const DEFAULT_MODEL: Partial<Record<AiProvider, string>> = { anthropic: "claude-sonnet-5-5" };

function Usage({ settings }: { settings: AiSettings }) {
  const { used_this_month: used, monthly_limit: limit } = settings;
  const resets = formatDate(settings.resets_at);
  if (limit !== null && used >= limit) {
    return (
      <p className="text-sm text-status-warning">
        All {limit} summaries for this month are used. New replies get summaries again from {resets}, or
        upgrade your plan.
      </p>
    );
  }
  return (
    <p className="text-sm text-muted-foreground">
      {limit === null ? `${used} summaries used this month.` : `${used} of ${limit} summaries used this month.`}{" "}
      The count starts again on {resets}.
    </p>
  );
}

function AiForm({ initial, onSaved }: { initial: AiSettings; onSaved: (settings: AiSettings) => void }) {
  const [choice, setChoice] = useState<Choice>(initial.enabled ? initial.mode : "off");
  const [provider, setProvider] = useState<AiProvider>(initial.provider ?? "anthropic");
  const [model, setModel] = useState(initial.model ?? DEFAULT_MODEL.anthropic ?? "");
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState<"save" | "test" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tested, setTested] = useState<AiTestResult | null>(null);
  const keySaved = initial.has_key && provider === initial.provider;

  function pickProvider(value: AiProvider) {
    setProvider(value);
    setModel(value === initial.provider ? (initial.model ?? "") : (DEFAULT_MODEL[value] ?? ""));
    setTested(null);
  }

  const ownKey = { provider, model: model.trim(), api_key: apiKey.trim() || null };

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body =
      choice === "off"
        ? { enabled: false, mode: initial.mode }
        : choice === "platform"
          ? { enabled: true, mode: "platform" }
          : { enabled: true, mode: "own", ...ownKey };
    setBusy("save");
    setError(null);
    try {
      onSaved(await api<AiSettings>(AI_SETTINGS, { method: "PUT", body }));
      setApiKey("");
      toast.success(choice === "off" ? "AI summaries are off." : "AI settings saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Saving failed.");
    } finally {
      setBusy(null);
    }
  }

  async function test() {
    setBusy("test");
    setError(null);
    setTested(null);
    try {
      setTested(await api<AiTestResult>(`${AI_SETTINGS}/test`, { method: "POST", body: ownKey }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The test failed.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <form onSubmit={save} className="space-y-4" noValidate>
      <FormMessage error={error} />
      <div className="space-y-1.5">
        <Label htmlFor="ai-choice">AI summaries</Label>
        <Select value={choice} onValueChange={(value) => setChoice(value as Choice)}>
          <SelectTrigger id="ai-choice" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(Object.keys(CHOICES) as Choice[]).map((key) => (
              <SelectItem key={key} value={key} disabled={key === "platform" && !initial.platform_available}>
                {CHOICES[key]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {!initial.platform_available && (
          <p className="text-xs text-muted-foreground">Inbox Fairy AI isn&apos;t set up on this server.</p>
        )}
      </div>

      {choice === "platform" && <Usage settings={initial} />}

      {choice === "own" && (
        <>
          <div className="space-y-1.5">
            <Label htmlFor="ai-provider">Provider</Label>
            <Select value={provider} onValueChange={(value) => pickProvider(value as AiProvider)}>
              <SelectTrigger id="ai-provider" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {(Object.keys(PROVIDERS) as AiProvider[]).map((key) => (
                  <SelectItem key={key} value={key}>
                    {PROVIDERS[key]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              These providers don&apos;t train on data sent through their API. Your provider bills you.
            </p>
          </div>
          <Field
            label="Model"
            name="model"
            value={model}
            onChange={(event) => setModel(event.target.value)}
            hint="The model name exactly as your provider writes it."
            autoComplete="off"
            required
          />
          <Field
            label="API key"
            name="api_key"
            type="password"
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            placeholder={keySaved ? "Saved. Leave empty to keep it." : "Paste your API key"}
            hint="Stored encrypted. It can't be shown again, only replaced."
            autoComplete="off"
          />
          {tested && (
            <p role="status" className="rounded-md bg-muted p-3 text-sm">
              It works. Sample summary: {tested.summary} ({AI_LABELS[tested.label]})
            </p>
          )}
        </>
      )}

      <div className="flex gap-2">
        <Button type="submit" disabled={busy !== null}>
          {busy === "save" ? "Saving…" : "Save"}
        </Button>
        {choice === "own" && (
          <Button type="button" variant="outline" disabled={busy !== null || !model.trim()} onClick={() => void test()}>
            {busy === "test" ? "Testing…" : "Test"}
          </Button>
        )}
      </div>
    </form>
  );
}

function AiSettingsPage() {
  const { currentOrg } = useAuth();
  const allowed = can.manageAi(currentOrg?.role);
  const settings = useApi<AiSettings>(allowed ? AI_SETTINGS : null);
  const [saved, setSaved] = useState<AiSettings | null>(null);
  if (!currentOrg) return null;
  const current = saved ?? settings.data;

  return (
    <>
      <PageHeader title="AI" />
      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>AI reply summaries</CardTitle>
          <CardDescription>
            New replies in your mailboxes&apos; Inbox get a one or two sentence summary and a label, such as
            Interested or Meeting request. While this is on, the new text of each reply (not the quoted
            history) is sent to the AI provider.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {!allowed ? (
            <p className="text-sm text-muted-foreground">Only owners and admins can change AI settings.</p>
          ) : settings.error && !current ? (
            <ErrorState error={settings.error} onRetry={settings.reload} />
          ) : !current ? (
            <LoadingState rows={3} label="Loading AI settings" />
          ) : (
            // Remounted after a save, so the form starts from what was saved.
            <AiForm key={JSON.stringify(current)} initial={current} onSaved={setSaved} />
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <AiSettingsPage />
    </RequireOrg>
  );
}
