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
import { AI_LABELS, AI_PROVIDERS, DEFAULT_AI_MODEL, formatDate } from "@/lib/format";
import { can } from "@/lib/permissions";
import type { AiMode, AiProvider, AiSettings, AiTestResult } from "@/lib/types";

const AI_SETTINGS = "/organizations/current/ai-settings";
type Choice = "off" | AiMode;
const CHOICES: Record<Choice, string> = {
  off: "Off",
  platform: "Inbox Fairy AI",
  own: "Your own API key",
};

function Usage({ settings }: { settings: AiSettings }) {
  const { used_this_month: used, monthly_limit: limit } = settings;
  const resets = formatDate(settings.resets_at);
  if (limit !== null && used >= limit) {
    return (
      <p className="text-sm text-status-warning">
        All {limit} AI uses for this month are used. AI works again from {resets}, or upgrade your plan.
      </p>
    );
  }
  return (
    <p className="text-sm text-muted-foreground">
      {limit === null ? `${used} AI uses this month.` : `${used} of ${limit} AI uses this month.`} Every
      summary, explanation and monthly email counts once. The count starts again on {resets}.
    </p>
  );
}

// What each feature sends to the AI provider, shown next to its switch.
const USES = [
  {
    key: "reply_summaries",
    label: "Reply summaries in the master inbox",
    hint: "Each new reply's text, not the quoted history, is sent to the AI provider.",
  },
  {
    key: "insights",
    label: "Explanations of your DMARC data, and Ask AI",
    hint: "When someone asks, the AI provider gets report numbers: sending IPs and their names, domains, pass and fail counts and DNS records, and the questions typed into Ask AI.",
  },
  {
    key: "monthly_summary",
    label: "A monthly summary email to owners and admins",
    hint: "At the start of each month, the AI provider gets last month's report numbers for your busiest domains, and owners and admins get its summary by email.",
  },
] as const;
type Use = (typeof USES)[number]["key"];

function AiForm({ initial, onSaved }: { initial: AiSettings; onSaved: (settings: AiSettings) => void }) {
  const [choice, setChoice] = useState<Choice>(initial.enabled ? initial.mode : "off");
  const [provider, setProvider] = useState<AiProvider>(initial.provider ?? "anthropic");
  const [model, setModel] = useState(initial.model ?? DEFAULT_AI_MODEL.anthropic ?? "");
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState<"save" | "test" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tested, setTested] = useState<AiTestResult | null>(null);
  const [uses, setUses] = useState<Record<Use, boolean>>({
    reply_summaries: initial.reply_summaries,
    insights: initial.insights,
    monthly_summary: initial.monthly_summary,
  });
  const keySaved = initial.has_key && provider === initial.provider;

  function pickProvider(value: AiProvider) {
    setProvider(value);
    setModel(value === initial.provider ? (initial.model ?? "") : (DEFAULT_AI_MODEL[value] ?? ""));
    setTested(null);
  }

  const ownKey = { provider, model: model.trim(), api_key: apiKey.trim() || null };

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (choice !== "off" && !Object.values(uses).some(Boolean)) {
      setError("Choose what to use AI for, or turn it off.");
      return;
    }
    const body =
      choice === "off"
        ? { enabled: false, mode: initial.mode, ...uses }
        : choice === "platform"
          ? { enabled: true, mode: "platform", ...uses }
          : { enabled: true, mode: "own", ...uses, ...ownKey };
    setBusy("save");
    setError(null);
    try {
      onSaved(await api<AiSettings>(AI_SETTINGS, { method: "PUT", body }));
      setApiKey("");
      toast.success(choice === "off" ? "AI is off." : "AI settings saved.");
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
        <Label htmlFor="ai-choice">AI</Label>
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

      {choice !== "off" && (
        <fieldset className="space-y-2">
          <legend className="mb-2 text-sm font-medium">Use it for</legend>
          {USES.map((use) => (
            <label key={use.key} className="flex gap-2 text-sm">
              <input
                type="checkbox"
                checked={uses[use.key]}
                onChange={(event) => setUses({ ...uses, [use.key]: event.target.checked })}
                className="mt-0.5 size-4 shrink-0 accent-primary"
              />
              <span>
                {use.label}
                <span className="block text-xs text-muted-foreground">{use.hint}</span>
              </span>
            </label>
          ))}
        </fieldset>
      )}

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
                {(Object.keys(AI_PROVIDERS) as AiProvider[]).map((key) => (
                  <SelectItem key={key} value={key}>
                    {AI_PROVIDERS[key]}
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
          <CardTitle>AI</CardTitle>
          <CardDescription>
            AI can summarize new replies in your mailboxes and label them, such as Interested or Meeting
            request, explain your DMARC reports in plain English, and sum up each month by email. Choose
            which AI to use and what for: nothing is sent to an AI provider for a use that is off.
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
