"use client";

import { AlertTriangle, CheckCircle2, Circle, CircleDot, XCircle } from "lucide-react";
import Link from "next/link";

import { CodeValue, CopyButton } from "@/components/common";
import { ErrorState, LoadingState } from "@/components/states";
import { DnsStatusBadge, StatusBadge } from "@/components/status";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ApiState } from "@/hooks/use-api";
import { formatDate, formatExact, formatPercent } from "@/lib/format";
import type { DnsCheck, EmailHealth, Finding, PolicyGuide } from "@/lib/types";
import { cn } from "@/lib/utils";

const STEPS: { step: PolicyGuide["step"]; label: string }[] = [
  { step: "setup", label: "Publish a record" },
  { step: "monitor", label: "Monitor (p=none)" },
  { step: "quarantine", label: "Quarantine" },
  { step: "reject", label: "Reject" },
];

function Stepper({ current }: { current: PolicyGuide["step"] }) {
  const at = current === "protected" ? STEPS.length : STEPS.findIndex((s) => s.step === current);
  return (
    <ol className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm" aria-label="Path to p=reject">
      {STEPS.map((s, i) => {
        const Icon = i < at ? CheckCircle2 : i === at ? CircleDot : Circle;
        return (
          <li
            key={s.step}
            aria-current={i === at ? "step" : undefined}
            className={cn("flex items-center gap-1.5", i === at ? "font-medium" : "text-muted-foreground")}
          >
            <Icon
              className={cn("size-4", i < at ? "text-status-good" : i === at && "text-primary")}
              aria-hidden
            />
            {s.label}
            {i < at && <span className="sr-only">(done)</span>}
            {i < STEPS.length - 1 && <span className="text-muted-foreground" aria-hidden>→</span>}
          </li>
        );
      })}
    </ol>
  );
}

function Fact({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <div>
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="font-medium tabular-nums">{value}</dd>
      {hint && <dd className="text-xs text-muted-foreground">{hint}</dd>}
    </div>
  );
}

/** Where the domain is on the way to p=reject, what blocks the next step, and the record for it. */
export function PolicyGuideCard({ state, domainName }: { state: ApiState<PolicyGuide>; domainName: string }) {
  const g = state.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>DMARC policy</CardTitle>
        <CardDescription>
          Move step by step to p=reject, so receivers refuse mail that pretends to be you. We suggest
          each step from your own reports; we never change your DNS.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {state.error ? (
          <ErrorState error={state.error} onRetry={state.reload} />
        ) : !g ? (
          <LoadingState rows={3} />
        ) : (
          <>
            <Stepper current={g.step} />
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <Fact
                label="Published policy"
                value={g.policy ? `p=${g.policy}` : "None found"}
                hint={g.policy_since ? `Since ${formatDate(g.policy_since)}` : undefined}
              />
              <Fact
                label="Subdomains (sp)"
                value={!g.policy ? "–" : g.subdomain_policy ? `sp=${g.subdomain_policy}` : "Same as p"}
              />
              <Fact label="Applies to (pct)" value={g.policy ? `${g.pct ?? 100}%` : "–"} />
              <Fact
                label="Your senders passing"
                value={formatPercent(g.own_messages ? g.own_passed / g.own_messages : null)}
                hint={`Target ${formatPercent(g.pass_target, 0)} · ${g.days_with_data} of ${g.min_days} days of reports`}
              />
            </dl>

            <p className="flex gap-2 text-sm">
              {g.ready || g.step === "protected" ? (
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-status-good" aria-hidden />
              ) : (
                <AlertTriangle className="mt-0.5 size-4 shrink-0 text-status-warning" aria-hidden />
              )}
              <span>{g.message}</span>
            </p>

            {g.ready && g.next_record && (
              <div className="space-y-2">
                <p className="text-sm">
                  Replace the TXT record at <code className="font-mono">_dmarc.{domainName}</code> with:
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="min-w-0 flex-1">
                    <CodeValue value={g.next_record} />
                  </div>
                  <CopyButton value={g.next_record} label="Copy record" />
                </div>
              </div>
            )}

            {g.to_fix.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-sm font-medium">Your senders with failing mail</h3>
                <ul className="divide-y rounded-md border text-sm">
                  {g.to_fix.map((s) => (
                    <li key={s.name} className="flex flex-wrap items-baseline justify-between gap-x-4 px-3 py-2">
                      <span className="font-medium">{s.name}</span>
                      <span className="tabular-nums text-muted-foreground">
                        {formatExact(s.messages - s.passed)} of {formatExact(s.messages)} failed
                      </span>
                    </li>
                  ))}
                </ul>
                <p className="text-xs text-muted-foreground">
                  Each needs SPF or DKIM set up for {domainName}. See{" "}
                  <Link href="/sources?failing=1" className="underline">
                    sending sources with failures
                  </Link>{" "}
                  for every IP.
                </p>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

function verdict(check: DnsCheck) {
  if (check.status !== "valid") return <DnsStatusBadge status={check.status} />;
  if (check.findings.some((f) => f.level === "error")) {
    return (
      <StatusBadge tone="critical" icon={XCircle}>
        Problem
      </StatusBadge>
    );
  }
  if (check.findings.length > 0) {
    return (
      <StatusBadge tone="warning" icon={AlertTriangle}>
        Needs attention
      </StatusBadge>
    );
  }
  return (
    <StatusBadge tone="good" icon={CheckCircle2}>
      OK
    </StatusBadge>
  );
}

function Findings({ findings }: { findings: Finding[] }) {
  if (findings.length === 0) return null;
  return (
    <ul className="space-y-1 text-sm">
      {findings.map((f) => (
        <li key={f.message} className="flex gap-2">
          {f.level === "error" ? (
            <XCircle className="mt-0.5 size-4 shrink-0 text-status-critical" aria-hidden />
          ) : (
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-status-warning" aria-hidden />
          )}
          <span>
            <span className="sr-only">{f.level === "error" ? "Problem: " : "Warning: "}</span>
            {f.message}
          </span>
        </li>
      ))}
    </ul>
  );
}

function CheckRow({ title, check }: { title: string; check: DnsCheck }) {
  return (
    <li className="space-y-2 py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="font-medium">{title}</div>
          <div className="truncate font-mono text-xs text-muted-foreground">{check.queried_name}</div>
        </div>
        <div className="flex items-center gap-2">
          {check.detail && <span className="text-xs text-muted-foreground">{check.detail}</span>}
          {verdict(check)}
        </div>
      </div>
      {check.value && <code className="block truncate text-xs" title={check.value}>{check.value}</code>}
      <Findings findings={check.findings} />
    </li>
  );
}

/** "DKIM: <selector>", from the name the key was looked up at. */
export function dkimLabel(check: DnsCheck): string {
  return `DKIM: ${check.queried_name.split("._domainkey.")[0]}`;
}

/** SPF, and the DKIM keys of the selectors your reports show, from the latest DNS check. */
export function EmailHealthCard({ state }: { state: ApiState<EmailHealth> }) {
  const h = state.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>SPF and DKIM</CardTitle>
        <CardDescription>
          Checked with every DNS check. DKIM keys are those your senders signed with in the last 30 days
          of reports, so there is nothing to type in.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {state.error ? (
          <ErrorState error={state.error} onRetry={state.reload} />
        ) : !h ? (
          <LoadingState rows={3} />
        ) : !h.spf ? (
          <p className="text-sm text-muted-foreground">Not checked yet. Run a DNS check.</p>
        ) : (
          <ul className="divide-y">
            <CheckRow title="SPF" check={h.spf} />
            {h.dkim.map((c) => (
              <CheckRow key={c.queried_name} title={dkimLabel(c)} check={c} />
            ))}
            {h.dkim.length === 0 && (
              <li className="py-3 text-sm text-muted-foreground last:pb-0">
                DKIM: no signatures for this domain in the last 30 days of reports yet. Services that sign
                mail as your domain show up here.
              </li>
            )}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
