"use client";

import Link from "next/link";

import { TrendChart } from "@/components/charts/trend-chart";
import { Meter, StatTile } from "@/components/common";
import { FilterBar, useFilters } from "@/components/filter-bar";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { DomainStatusBadge, YesNo } from "@/components/status";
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
import type { Overview, Trends } from "@/lib/types";

export default function DashboardPage() {
  const { filters } = useFilters();
  const query = periodQuery(filters);
  const overview = useApi<Overview>("/dashboard/overview", query);
  const trends = useApi<Trends>("/analytics/trends", {
    ...query,
    interval: filters.days > 90 ? "week" : "day",
  });
  const qs = filterQueryString(filters);

  return (
    <>
      <PageHeader title="Dashboard" description="DMARC results from aggregate reports, by message count." />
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
      <section aria-label="Summary" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="Messages evaluated" value={formatCount(s.messages)} detail={`${formatExact(overview.reports)} reports`} />
        <StatTile
          label="DMARC pass rate"
          value={formatPercent(s.dmarc_pass_rate)}
          detail={`${formatExact(s.dmarc_pass)} messages passed`}
        />
        <StatTile
          label="DMARC fail rate"
          value={formatPercent(ratio(s.dmarc_fail, s.messages))}
          detail={`${formatExact(s.dmarc_fail)} messages failed`}
        />
        <StatTile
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

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Authentication</CardTitle>
            <CardDescription>
              Share of messages where the domain was aligned with the visible From domain. Only aligned
              results count towards DMARC.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Meter label="DKIM aligned pass" value={s.dkim_aligned_pass} total={s.messages} />
            <Meter label="SPF aligned pass" value={s.spf_aligned_pass} total={s.messages} />
            <Meter label="Both aligned" value={s.both_aligned_pass} total={s.messages} />
            <p className="text-xs text-muted-foreground">
              Any DKIM pass (aligned or not): {formatExact(s.dkim_raw_pass)} · Any SPF pass:{" "}
              {formatExact(s.spf_raw_pass)} messages. A pass for an unrelated domain does not satisfy DMARC.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Domain reporting status</CardTitle>
            <CardDescription>DNS setup and whether reports have actually arrived.</CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Domain</TableHead>
                  <TableHead>DNS</TableHead>
                  <TableHead>Reports</TableHead>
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
                      <YesNo
                        value={d.reports_received}
                        yes={`Last ${formatDate(d.last_report_at)}`}
                        no="None received yet"
                      />
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatPercent(ratio(d.dmarc_pass, d.messages))}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>

      {!noData && (
        <div className="grid gap-6 lg:grid-cols-2">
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
                    <TableHead className="text-right">Pass rate</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {overview.top_sources.map((src) => (
                    <TableRow key={src.source_ip}>
                      <TableCell className="font-mono text-sm">
                        <Link href={`/sources/${encodeURIComponent(src.source_ip)}${qs}`} className="hover:underline">
                          {src.source_ip}
                        </Link>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{formatExact(src.messages)}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatPercent(src.dmarc_pass_rate)}</TableCell>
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
