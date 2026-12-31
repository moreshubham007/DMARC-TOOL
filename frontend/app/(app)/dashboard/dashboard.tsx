"use client";

import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FileText,
  Mail,
  RotateCw,
  ShieldAlert,
  ShieldCheck,
  ShieldX,
  TrendingDown,
  TrendingUp,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";

import { TrendChart } from "@/components/charts/trend-chart";
import { Meter, StatTile } from "@/components/common";
import { FilterBar, useFilters } from "@/components/filter-bar";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { DomainStatusBadge, StatusBadge, YesNo } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useApi } from "@/hooks/use-api";
import { filterQueryString, periodQuery } from "@/lib/filters";
import { formatCount, formatDate, formatExact, formatPercent, ratio } from "@/lib/format";
import type { DmarcPolicy, Overview, TrendPoint, Trends } from "@/lib/types";
import { cn } from "@/lib/utils";

export default function Dashboard() {
  const { filters } = useFilters();
  const query = periodQuery(filters);
  const overview = useApi<Overview>("/dashboard/overview", query);
  const trends = useApi<Trends>("/analytics/trends", {
    ...query,
    interval: filters.days > 90 ? "week" : "day",
  });
  const qs = filterQueryString(filters);
  // Cached data is shown at once; this is true while the fresh copy is still on its way.
  const updating = (overview.loading && !!overview.data) || (trends.loading && !!trends.data);

  return (
    <>
      <PageHeader
        title="Dashboard"
        actions={
          overview.data && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                overview.reload();
                trends.reload();
              }}
              disabled={updating}
            >
              <RotateCw className={cn(updating && "animate-spin")} aria-hidden />
              {updating ? "Updating…" : "Refresh"}
            </Button>
          )
        }
        description={
          overview.data
            ? `DMARC results from aggregate reports, by message count · ${formatDate(overview.data.period.start)} – ${formatDate(overview.data.period.end)} (UTC)`
            : "DMARC results from aggregate reports, by message count."
        }
      />
      <FilterBar />
      {overview.error ? (
        <ErrorState error={overview.error} onRetry={overview.reload} />
      ) : !overview.data ? (
        <LoadingState rows={6} label="Loading dashboard" />
      ) : overview.data.domains.length === 0 && !filters.domainId ? (
        <EmptyState
          title="Add your first domain"
          description="Add a domain to get its reporting address and DNS instructions. Reports start arriving about a day after DNS is updated."
          action={
            <Button asChild>
              <Link href="/domains/new">Add domain</Link>
            </Button>
          }
        />
      ) : (
        <DashboardBody overview={overview.data} trends={trends.data} trendsError={trends.error} qs={qs} />
      )}
    </>
  );
}

/** Pass-rate thresholds commonly used before moving a domain to p=reject. */
function health(rate: number | null): { label: string; tone: string; icon: LucideIcon } {
  if (rate === null) return { label: "No data yet", tone: "text-muted-foreground", icon: Mail };
  if (rate >= 0.98) return { label: "Healthy", tone: "text-status-good", icon: ShieldCheck };
  if (rate >= 0.9) return { label: "Needs attention", tone: "text-status-warning", icon: ShieldAlert };
  return { label: "At risk", tone: "text-status-critical", icon: ShieldX };
}

/** Pass rate in the second half of the period minus the first half, in percentage points. */
function passRateChange(points: TrendPoint[]): number | null {
  const half = Math.floor(points.length / 2);
  const rate = (ps: TrendPoint[]) =>
    ratio(
      ps.reduce((n, p) => n + p.dmarc_pass, 0),
      ps.reduce((n, p) => n + p.messages, 0),
    );
  const before = rate(points.slice(0, half));
  const after = rate(points.slice(half));
  return half > 0 && before !== null && after !== null ? (after - before) * 100 : null;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

type Finding = { tone: "warning" | "critical"; text: string; href: string };

function findings(overview: Overview, qs: string): Finding[] {
  const live = overview.domains.filter((d) => d.status !== "disabled");
  const pending = live.filter((d) => d.status === "pending").length;
  const silent = live.filter((d) => d.status === "active" && !d.reports_received).length;
  const unenforced = live.filter((d) => d.dmarc_policy === "none" || d.dmarc_policy === null).length;
  const failingSources = overview.top_sources.filter((s) => s.dmarc_fail > 0).length;
  const out: Finding[] = [];
  if (overview.summary.dmarc_fail > 0)
    out.push({
      tone: "critical",
      text: `${formatExact(overview.summary.dmarc_fail)} messages failed DMARC${failingSources ? `, from ${plural(failingSources, "top source")}` : ""}.`,
      href: `/sources${qs}`,
    });
  if (pending) out.push({ tone: "warning", text: `${plural(pending, "domain")} still waiting for DNS setup.`, href: "/domains" });
  if (silent)
    out.push({ tone: "warning", text: `${plural(silent, "verified domain")} with no reports received so far.`, href: "/domains" });
  if (unenforced)
    out.push({
      tone: "warning",
      text: `${plural(unenforced, "domain")} not enforcing DMARC (p=none or no record): failing mail is still delivered.`,
      href: "/domains",
    });
  return out;
}

function HealthCard({ overview, trends, qs }: { overview: Overview; trends: Trends | undefined; qs: string }) {
  const s = overview.summary;
  const h = health(s.dmarc_pass_rate);
  const change = trends ? passRateChange(trends.points) : null;
  const items = findings(overview, qs);

  return (
    <Card>
      <CardContent className="grid gap-6 md:grid-cols-[minmax(0,16rem)_1fr]">
        <div className="space-y-2 md:border-r md:pr-6">
          <p className="text-sm text-muted-foreground">Authentication health</p>
          <p className={cn("flex items-center gap-2 text-xl font-semibold", h.tone)}>
            <h.icon className="size-6" aria-hidden />
            {h.label}
          </p>
          <p className={cn("text-4xl font-semibold tabular-nums", h.tone)}>{formatPercent(s.dmarc_pass_rate)}</p>
          <p className="text-xs text-muted-foreground">of messages passed DMARC in this period</p>
          {change !== null && Math.abs(change) >= 0.1 && (
            <p className={cn("flex items-center gap-1 text-xs", change > 0 ? "text-status-good" : "text-status-critical")}>
              {change > 0 ? <TrendingUp className="size-3.5" aria-hidden /> : <TrendingDown className="size-3.5" aria-hidden />}
              {change > 0 ? "Up" : "Down"} {Math.abs(change).toFixed(1)} points against the first half of the period
            </p>
          )}
        </div>
        <div>
          <h2 className="mb-2 text-sm font-medium">Things to look at</h2>
          {items.length === 0 ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <CheckCircle2 className="size-4 text-status-good" aria-hidden />
              Nothing needs your attention. Every domain is set up, reporting and enforcing.
            </p>
          ) : (
            <ul className="divide-y rounded-lg border">
              {items.map((f) => (
                <li key={f.text}>
                  <Link
                    href={f.href}
                    className="group flex items-center gap-3 px-3 py-2.5 text-sm transition-colors hover:bg-muted"
                  >
                    <AlertTriangle
                      className={cn("size-4 shrink-0", f.tone === "critical" ? "text-status-critical" : "text-status-warning")}
                      aria-label={f.tone === "critical" ? "Problem" : "Warning"}
                    />
                    <span className="flex-1">{f.text}</span>
                    <ArrowRight
                      className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5"
                      aria-hidden
                    />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

const DISPOSITIONS = [
  { key: "disposition_none", label: "Delivered", hint: "no action taken", color: "bg-series-pass" },
  { key: "disposition_quarantine", label: "Quarantined", hint: "sent to spam", color: "bg-status-warning" },
  { key: "disposition_reject", label: "Rejected", hint: "refused by the receiver", color: "bg-status-critical" },
] as const;

function DispositionCard({ summary }: { summary: Overview["summary"] }) {
  const total = summary.messages;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Receiver actions</CardTitle>
        <CardDescription>What receiving mail servers did with your messages.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex h-3 w-full gap-0.5 overflow-hidden rounded-full bg-muted" aria-hidden>
          {DISPOSITIONS.map((d) =>
            summary[d.key] > 0 ? (
              <div key={d.key} className={cn("bar-grow", d.color)} style={{ width: `${(summary[d.key] / total) * 100}%` }} />
            ) : null,
          )}
        </div>
        <ul className="space-y-2 text-sm">
          {DISPOSITIONS.map((d) => (
            <li key={d.key} className="flex items-center gap-2">
              <span className={cn("size-2.5 rounded-[2px]", d.color)} aria-hidden />
              <span className="flex-1">
                {d.label} <span className="text-xs text-muted-foreground">({d.hint})</span>
              </span>
              <span className="tabular-nums">
                <span className="font-medium">{formatPercent(ratio(summary[d.key], total))}</span>
                <span className="text-muted-foreground"> · {formatExact(summary[d.key])}</span>
              </span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

const POLICIES: { key: DmarcPolicy | null; label: string; hint: string; color: string }[] = [
  { key: "reject", label: "p=reject", hint: "fully protected", color: "bg-status-good" },
  { key: "quarantine", label: "p=quarantine", hint: "failing mail goes to spam", color: "bg-status-warning" },
  { key: "none", label: "p=none", hint: "monitoring only", color: "bg-viz-axis" },
  { key: null, label: "No record found", hint: "not protected", color: "bg-status-critical" },
];

function PolicyCard({ domains }: { domains: Overview["domains"] }) {
  const live = domains.filter((d) => d.status !== "disabled");
  const enforced = live.filter((d) => d.dmarc_policy === "reject" || d.dmarc_policy === "quarantine").length;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Policy enforcement</CardTitle>
        <CardDescription>
          {live.length === 0
            ? "No active domains."
            : `${enforced} of ${plural(live.length, "domain")} enforce DMARC (from the last DNS check).`}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <ul className="space-y-2 text-sm">
          {POLICIES.map((p) => (
            <li key={p.label} className="flex items-center gap-2">
              <span className={cn("size-2.5 rounded-[2px]", p.color)} aria-hidden />
              <span className="flex-1">
                <code className="font-mono">{p.label}</code>{" "}
                <span className="text-xs text-muted-foreground">({p.hint})</span>
              </span>
              <span className="font-medium tabular-nums">{live.filter((d) => d.dmarc_policy === p.key).length}</span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

function PolicyBadge({ policy }: { policy: DmarcPolicy | null }) {
  if (policy === null)
    return (
      <StatusBadge tone="neutral" icon={ShieldX}>
        Not found
      </StatusBadge>
    );
  const tone = policy === "reject" ? "good" : policy === "quarantine" ? "warning" : "neutral";
  return (
    <StatusBadge tone={tone} icon={policy === "none" ? ShieldAlert : ShieldCheck}>
      p={policy}
    </StatusBadge>
  );
}

/** Pass rate with a small bar, coloured by the same thresholds as the health card. */
function PassRate({ pass, total }: { pass: number; total: number }) {
  const rate = ratio(pass, total);
  return (
    <div className="flex items-center justify-end gap-2">
      {rate !== null && (
        <div className="h-1.5 w-16 overflow-hidden rounded-full bg-muted" aria-hidden>
          <div
            className={cn("bar-grow h-full", rate >= 0.98 ? "bg-status-good" : rate >= 0.9 ? "bg-status-warning" : "bg-status-critical")}
            style={{ width: `${rate * 100}%` }}
          />
        </div>
      )}
      <span className="w-14 tabular-nums">{formatPercent(rate)}</span>
    </div>
  );
}

function DashboardBody({
  overview,
  trends,
  trendsError,
  qs,
}: {
  overview: Overview;
  trends: Trends | undefined;
  trendsError: Error | undefined;
  qs: string;
}) {
  const s = overview.summary;
  const noData = s.messages === 0;

  return (
    <>
      <HealthCard overview={overview} trends={trends} qs={qs} />

      <section aria-label="Summary" className="stagger grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile
          icon={Mail}
          color="var(--metric-teal)"
          label="Messages evaluated"
          value={formatCount(s.messages)}
          detail={`${formatExact(overview.reports)} reports`}
        />
        <StatTile
          icon={ShieldCheck}
          color="var(--series-pass)"
          label="DMARC pass rate"
          value={formatPercent(s.dmarc_pass_rate)}
          detail={`${formatExact(s.dmarc_pass)} messages passed`}
        />
        <StatTile
          icon={ShieldX}
          color="var(--series-fail)"
          label="DMARC fail rate"
          value={formatPercent(ratio(s.dmarc_fail, s.messages))}
          detail={`${formatExact(s.dmarc_fail)} messages failed`}
        />
        <StatTile
          icon={FileText}
          color="var(--status-warning)"
          label="Quarantined or rejected"
          value={formatCount(s.disposition_quarantine + s.disposition_reject)}
          detail={`${formatExact(s.disposition_reject)} rejected by receivers`}
        />
      </section>

      <Card>
        <CardHeader>
          <CardTitle>Message volume</CardTitle>
          <CardDescription>Messages per {trends?.interval ?? "day"} by DMARC result (UTC).</CardDescription>
        </CardHeader>
        <CardContent>
          {trendsError ? (
            <ErrorState error={trendsError} />
          ) : !trends ? (
            <LoadingState rows={4} label="Loading chart" />
          ) : noData ? (
            <EmptyState
              title="No reports in this period"
              description="Receivers usually send aggregate reports once a day, about 24 hours after your DMARC record points to us. Check each domain's setup status below."
            />
          ) : (
            <TrendChart points={trends.points} interval={trends.interval} />
          )}
        </CardContent>
      </Card>

      <div className="stagger grid gap-6 lg:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle>Authentication</CardTitle>
            <CardDescription>
              Share of messages aligned with the visible From domain. Only aligned results count
              towards DMARC.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Meter color="var(--metric-teal)" label="DKIM aligned pass" value={s.dkim_aligned_pass} total={s.messages} />
            <Meter label="SPF aligned pass" value={s.spf_aligned_pass} total={s.messages} />
            <Meter color="var(--metric-pink)" label="Both aligned" value={s.both_aligned_pass} total={s.messages} />
            <p className="text-xs text-muted-foreground">
              Any DKIM pass (aligned or not): {formatExact(s.dkim_raw_pass)} · Any SPF pass:{" "}
              {formatExact(s.spf_raw_pass)} messages. A pass for an unrelated domain does not satisfy DMARC.
            </p>
          </CardContent>
        </Card>
        <DispositionCard summary={s} />
        <PolicyCard domains={overview.domains} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Domain reporting status</CardTitle>
          <CardDescription>DNS setup, published policy and whether reports have actually arrived.</CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Domain</TableHead>
                <TableHead>DNS</TableHead>
                <TableHead>Policy</TableHead>
                <TableHead>Reports</TableHead>
                <TableHead className="text-right">Messages</TableHead>
                <TableHead className="text-right">Pass rate</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {overview.domains.map((d) => (
                <TableRow key={d.id}>
                  <TableCell className="font-medium">
                    <Link href={`/domains/${d.id}`} className="hover:underline">
                      {d.domain_name}
                    </Link>
                  </TableCell>
                  <TableCell>
                    <DomainStatusBadge status={d.status} />
                  </TableCell>
                  <TableCell>
                    <PolicyBadge policy={d.dmarc_policy} />
                  </TableCell>
                  <TableCell>
                    <YesNo
                      value={d.reports_received}
                      yes={`Last ${formatDate(d.last_report_at)}`}
                      no="None received yet"
                    />
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{formatExact(d.messages)}</TableCell>
                  <TableCell className="text-right">
                    <PassRate pass={d.dmarc_pass} total={d.messages} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {!noData && (
        <div className="stagger grid gap-6 2xl:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle>Top sending IPs</CardTitle>
              <CardDescription>By message volume in this period.</CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Source IP</TableHead>
                    <TableHead className="text-right">Messages</TableHead>
                    <TableHead className="text-right">Failed</TableHead>
                    <TableHead className="text-right">Pass rate</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {overview.top_sources.map((src) => (
                    <TableRow key={src.source_ip}>
                      <TableCell className="font-mono text-sm">
                        {src.sender.name && <div className="font-sans font-medium">{src.sender.name}</div>}
                        <Link href={`/sources/${encodeURIComponent(src.source_ip)}${qs}`} className="hover:underline">
                          {src.source_ip}
                        </Link>
                        <div className="font-sans text-xs text-muted-foreground">
                          {plural(src.reports, "report")} · last seen {formatDate(src.last_seen)}
                        </div>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{formatExact(src.messages)}</TableCell>
                      <TableCell
                        className={cn("text-right tabular-nums", src.dmarc_fail > 0 && "font-medium text-status-critical")}
                      >
                        {formatExact(src.dmarc_fail)}
                      </TableCell>
                      <TableCell className="text-right">
                        <PassRate pass={src.dmarc_pass} total={src.messages} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <Button asChild variant="link" className="mt-2 px-0">
                <Link href={`/sources${qs}`}>All sending sources</Link>
              </Button>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Recent reports</CardTitle>
              <CardDescription>Newest aggregate reports received.</CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Reporter</TableHead>
                    <TableHead>Period</TableHead>
                    <TableHead className="text-right">Messages</TableHead>
                    <TableHead className="text-right">Pass rate</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {overview.recent_reports.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell>
                        <Link href={`/reports/${r.id}`} className="font-medium hover:underline">
                          {r.reporter_org}
                        </Link>
                        <div className="text-xs text-muted-foreground">{r.domain_name}</div>
                      </TableCell>
                      <TableCell>{formatDate(r.date_begin)}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatExact(r.messages)}</TableCell>
                      <TableCell className="text-right">
                        <PassRate pass={r.dmarc_pass} total={r.messages} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <Button asChild variant="link" className="mt-2 px-0">
                <Link href={`/reports${qs}`}>All reports</Link>
              </Button>
            </CardContent>
          </Card>
        </div>
      )}
    </>
  );
}
