"use client";

import { Lock, LockOpen, Server } from "lucide-react";

import { RequireOrg } from "@/components/app-shell";
import { Pagination, StatTile } from "@/components/common";
import { FilterBar, useFilters } from "@/components/filter-bar";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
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
import { periodQuery } from "@/lib/filters";
import { formatCount, formatDate, formatExact, formatPercent, ratio } from "@/lib/format";
import type { Page, TlsReportListItem, TlsSummary } from "@/lib/types";

const PAGE_SIZE = 25;

// RFC 8460 section 4.3 result types, in plain words.
const RESULT_TYPES: Record<string, string> = {
  "starttls-not-supported": "Your mail server did not offer encryption (STARTTLS).",
  "certificate-host-mismatch": "The certificate does not match the mail server's name.",
  "certificate-expired": "The mail server's certificate has expired.",
  "certificate-not-trusted": "The certificate is not signed by a trusted authority.",
  "validation-failure": "The certificate could not be validated.",
  "tlsa-invalid": "The DANE (TLSA) record is invalid.",
  "dnssec-invalid": "DNSSEC validation of the records failed.",
  "dane-required": "DANE was required but could not be used.",
  "sts-policy-fetch-error": "The MTA-STS policy file could not be downloaded.",
  "sts-policy-invalid": "The MTA-STS policy file is invalid.",
  "sts-webpki-invalid": "The MTA-STS policy site's certificate is not valid.",
};

const POLICY_LABELS: Record<string, string> = {
  sts: "MTA-STS",
  tlsa: "DANE",
  "no-policy-found": "No policy",
};

function TlsReportsPage() {
  const { filters, page, setPage } = useFilters();
  const query = periodQuery(filters);
  const summary = useApi<TlsSummary>("/tls-reports/summary", query);
  const reports = useApi<Page<TlsReportListItem>>("/tls-reports", {
    ...query,
    page,
    page_size: PAGE_SIZE,
  });

  const error = summary.error ?? reports.error;
  const s = summary.data;
  const total = s ? s.successful_sessions + s.failed_sessions : 0;

  return (
    <>
      <PageHeader
        title="TLS reports"
        description="Whether mail sent to your domains arrived over an encrypted connection, from senders' daily SMTP TLS reports."
      />
      <FilterBar />
      {error ? (
        <ErrorState
          error={error}
          onRetry={() => {
            summary.reload();
            reports.reload();
          }}
        />
      ) : !s || !reports.data ? (
        <LoadingState rows={6} />
      ) : s.reports === 0 ? (
        <EmptyState
          title="No TLS reports in this period"
          description="Add the SMTP TLS reporting record shown on each domain's setup page. Senders such as Google and Microsoft then report once a day."
        />
      ) : (
        <>
          <section aria-label="Summary" className="stagger grid grid-cols-1 gap-3 sm:grid-cols-3">
            <StatTile
              icon={Server}
              label="Connections"
              value={formatCount(total)}
              detail={`${formatExact(s.reports)} reports`}
            />
            <StatTile
              icon={Lock}
              label="Encrypted successfully"
              value={formatPercent(ratio(s.successful_sessions, total))}
              detail={`${formatExact(s.successful_sessions)} connections`}
            />
            <StatTile
              icon={LockOpen}
              label="Failed"
              value={formatCount(s.failed_sessions)}
              detail={`${formatPercent(ratio(s.failed_sessions, total))} of connections`}
            />
          </section>

          {s.failures.length > 0 && (
            <Card>
              <CardHeader>
                <CardTitle>Why connections failed</CardTitle>
                <CardDescription>By failure type and receiving mail server, most failures first.</CardDescription>
              </CardHeader>
              <CardContent className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Failure</TableHead>
                      <TableHead>Mail server</TableHead>
                      <TableHead className="text-right">Failed connections</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {s.failures.map((f) => (
                      <TableRow key={`${f.result_type}|${f.receiving_mx_hostname}`}>
                        <TableCell>
                          <code className="font-mono text-sm">{f.result_type}</code>
                          {RESULT_TYPES[f.result_type] && (
                            <div className="text-xs text-muted-foreground">{RESULT_TYPES[f.result_type]}</div>
                          )}
                        </TableCell>
                        <TableCell className="font-mono text-sm">{f.receiving_mx_hostname ?? "–"}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatExact(f.sessions)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}

          <div className="rounded-xl border bg-card p-2 shadow-xs">
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Reporter</TableHead>
                    <TableHead>Domain</TableHead>
                    <TableHead>Period (UTC)</TableHead>
                    <TableHead>Policy</TableHead>
                    <TableHead className="text-right">Connections</TableHead>
                    <TableHead className="text-right">Failed</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {reports.data.items.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell>
                        <span className="font-medium">{r.reporter_org}</span>
                        <div className="max-w-56 truncate text-xs text-muted-foreground" title={r.external_report_id}>
                          {r.external_report_id}
                        </div>
                      </TableCell>
                      <TableCell>{r.domain_name}</TableCell>
                      <TableCell className="whitespace-nowrap">
                        {formatDate(r.date_begin)}
                        {formatDate(r.date_end) !== formatDate(r.date_begin) && ` – ${formatDate(r.date_end)}`}
                      </TableCell>
                      <TableCell>{r.policy_types.map((p) => POLICY_LABELS[p] ?? p).join(", ")}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatExact(r.successful_sessions + r.failed_sessions)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{formatExact(r.failed_sessions)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            <Pagination page={page} pageSize={PAGE_SIZE} total={reports.data.total} onPage={setPage} />
          </div>
        </>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <TlsReportsPage />
    </RequireOrg>
  );
}
