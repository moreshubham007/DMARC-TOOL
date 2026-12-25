"use client";

import { Sparkles } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { ErrorState, LoadingState } from "@/components/states";
import { SenderVerdictBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDate, formatDateTime } from "@/lib/format";
import { can } from "@/lib/permissions";
import type { AiInsightsStatus, DomainExplanation, Explanation, Role, SenderExplanation } from "@/lib/types";

const DESCRIPTIONS = {
  domain: "What the last 30 days of reports say about this domain, and what to fix, in plain English.",
  source: "Who this IP probably is and what to do about it, from the last 30 days of reports.",
};

function DomainBody({ content }: { content: DomainExplanation }) {
  return (
    <>
      <p>{content.summary}</p>
      {content.issues.length > 0 && (
        <ol aria-label="Issues" className="space-y-2">
          {content.issues.map((issue, i) => (
            <li key={i} className="space-y-1 rounded-md border p-3">
              <p className="font-medium">{issue.problem}</p>
              <p className="text-muted-foreground">
                <span className="font-medium text-foreground">Likely cause:</span> {issue.cause}
              </p>
              <p className="text-muted-foreground">
                <span className="font-medium text-foreground">Fix:</span> {issue.fix}
              </p>
            </li>
          ))}
        </ol>
      )}
      <p>
        <span className="font-medium">Next step:</span> {content.next_step}
      </p>
    </>
  );
}

function SenderBody({ content }: { content: SenderExplanation }) {
  return (
    <>
      <SenderVerdictBadge verdict={content.verdict} />
      <p>{content.summary}</p>
      {content.steps.length > 0 && (
        <ol aria-label="Steps" className="list-decimal space-y-1 pl-5">
          {content.steps.map((step, i) => (
            <li key={i}>{step}</li>
          ))}
        </ol>
      )}
    </>
  );
}

/** Explanations and Ask AI share one switch, which owners and admins turn on. */
export function AiOffNote({ role }: { role: Role | undefined }) {
  return (
    <p className="text-sm text-muted-foreground">
      AI explanations and Ask AI are off.{" "}
      {can.manageAi(role) ? (
        <Link href="/settings/ai" className="underline underline-offset-4">
          Turn them on in Settings → AI.
        </Link>
      ) : (
        "An owner or admin can turn them on under Settings → AI."
      )}
    </p>
  );
}

/**
 * The AI's explanation of a domain or a sending IP: the saved one, which every member can read,
 * and a button for analysts and up to ask for a new one (it uses the AI allowance). Shown as
 * plain text, so nothing in it can be a link.
 */
export function AiExplanationCard({ kind, subject }: { kind: "domain" | "source"; subject: string }) {
  const { currentOrg } = useAuth();
  const path = `/ai/explanations/${kind === "domain" ? "domains" : "sources"}/${encodeURIComponent(subject)}`;
  const status = useApi<AiInsightsStatus>("/ai/status");
  const saved = useApi<Explanation | null>(path);
  const [made, setMade] = useState<{ path: string; explanation: Explanation } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const role = currentOrg?.role;
  const explanation = made?.path === path ? made.explanation : saved.data;

  async function explain() {
    setBusy(true);
    setError(null);
    try {
      setMade({ path, explanation: await api<Explanation>(path, { method: "POST" }) });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The explanation failed. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="size-4" aria-hidden />
          AI explanation
        </CardTitle>
        <CardDescription>{DESCRIPTIONS[kind]}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {saved.error ? (
          <ErrorState error={saved.error} onRetry={saved.reload} />
        ) : saved.loading || status.loading ? (
          <LoadingState rows={2} label="Loading the AI explanation" />
        ) : (
          <>
            {explanation && (
              <section aria-label="AI explanation" className="space-y-3 text-sm">
                {kind === "domain" ? (
                  <DomainBody content={explanation.content as DomainExplanation} />
                ) : (
                  <SenderBody content={explanation.content as SenderExplanation} />
                )}
                <p className="text-xs text-muted-foreground">
                  Written by AI from the reports of {formatDate(explanation.period.start)} to{" "}
                  {formatDate(explanation.period.end)}, so it may be inaccurate. Asked
                  {explanation.created_by ? ` by ${explanation.created_by}` : ""} on{" "}
                  {formatDateTime(explanation.created_at)}.
                </p>
              </section>
            )}
            {error && (
              <p role="alert" className="text-sm text-destructive">
                {error}
              </p>
            )}
            {!status.data?.insights ? (
              <AiOffNote role={role} />
            ) : can.useAi(role) ? (
              <div className="flex flex-wrap items-center gap-3">
                <Button
                  variant={explanation ? "outline" : "default"}
                  disabled={busy}
                  onClick={() => void explain()}
                >
                  {busy ? "Reading the reports…" : explanation ? "Explain again" : "Explain with AI"}
                </Button>
                {busy && <span className="text-xs text-muted-foreground">This can take a minute.</span>}
              </div>
            ) : (
              !explanation && (
                <p className="text-sm text-muted-foreground">
                  No explanation yet. Analysts, admins and owners can ask for one.
                </p>
              )
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
