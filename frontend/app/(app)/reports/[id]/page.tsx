"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { RequireOrg } from "@/components/app-shell";
import { Pagination, StatTile } from "@/components/common";
import { RecordsTable } from "@/components/records-table";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useApi } from "@/hooks/use-api";
import { formatCount, formatDateTime, formatExact, formatPercent } from "@/lib/format";
import type { ReportDetail } from "@/lib/types";

const PAGE_SIZE = 50;
const ALIGNMENT = { r: "relaxed", s: "strict" } as const;

function ReportDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [page, setPage] = useState(1);
  const report = useApi<ReportDetail>(`/reports/${id}`, { page, page_size: PAGE_SIZE });

  if (report.error) return <ErrorState error={report.error} onRetry={report.reload} />;
  if (!report.data) return <LoadingState rows={6} />;
  const r = report.data;

  return (
    <>
      <PageHeader
        title={`Report from ${r.reporter_org}`}
        description={
          <>
            <Link href={`/domains/${r.domain_id}`} className="hover:underline">
              {r.domain_name}
            </Link>{" "}
            · {formatDateTime(r.date_begin)} – {formatDateTime(r.date_end)}
          </>
        }
      />
      <section className="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-label="Report summary">
        <StatTile label="Messages" value={formatCount(r.summary.messages)} />
        <StatTile label="DMARC pass rate" value={formatPercent(r.summary.dmarc_pass_rate)} />
        <StatTile label="DMARC fail" value={formatCount(r.summary.dmarc_fail)} detail="messages" />
        <StatTile label="Source records" value={formatExact(r.records.total)} />
      </section>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Report</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="grid grid-cols-[9rem_1fr] gap-y-1.5 text-sm">
              <dt className="text-muted-foreground">Report ID</dt>
              <dd className="break-all font-mono text-xs">{r.external_report_id}</dd>
              <dt className="text-muted-foreground">Reporter contact</dt>
              <dd className="break-all">{r.reporter_email ?? "–"}</dd>
              <dt className="text-muted-foreground">Received</dt>
              <dd>{formatDateTime(r.received_at)}</dd>
            </dl>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Policy published</CardTitle>
            <CardDescription>The DMARC record the receiver saw for {r.policy.domain}.</CardDescription>
          </CardHeader>
          <CardContent>
            <dl className="grid grid-cols-[9rem_1fr] gap-y-1.5 text-sm">
              <dt className="text-muted-foreground">Policy (p)</dt>
              <dd>{r.policy.p}</dd>
              <dt className="text-muted-foreground">Subdomains (sp)</dt>
              <dd>{r.policy.sp ?? "–"}</dd>
              <dt className="text-muted-foreground">Percentage</dt>
              <dd>{r.policy.pct ?? 100}%</dd>
              <dt className="text-muted-foreground">DKIM alignment</dt>
              <dd>{r.policy.adkim ? ALIGNMENT[r.policy.adkim] : "relaxed (default)"}</dd>
              <dt className="text-muted-foreground">SPF alignment</dt>
              <dd>{r.policy.aspf ? ALIGNMENT[r.policy.aspf] : "relaxed (default)"}</dd>
            </dl>
          </CardContent>
        </Card>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Records</CardTitle>
          <CardDescription>
            One row per sending IP and result combination, largest first. DMARC passes when DKIM or SPF passes{" "}
            <em>and</em> is aligned with the From domain.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <RecordsTable records={r.records.items} />
          <Pagination page={page} pageSize={PAGE_SIZE} total={r.records.total} onPage={setPage} />
        </CardContent>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <ReportDetailPage />
    </RequireOrg>
  );
}
