"use client";

import Link from "next/link";

import { RequireOrg } from "@/components/app-shell";
import { Pagination } from "@/components/common";
import { FilterBar, useFilters } from "@/components/filter-bar";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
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
import { formatDate, formatExact, formatPercent, ratio } from "@/lib/format";
import type { Page, ReportListItem } from "@/lib/types";

const PAGE_SIZE = 25;

function ReportsPage() {
  const { filters, page, setPage } = useFilters();
  const reports = useApi<Page<ReportListItem>>("/reports", {
    ...periodQuery(filters),
    page,
    page_size: PAGE_SIZE,
  });

  return (
    <>
      <PageHeader title="Reports" description="Aggregate reports received from mailbox providers." />
      <FilterBar />
      {reports.error ? (
        <ErrorState error={reports.error} onRetry={reports.reload} />
      ) : !reports.data ? (
        <LoadingState rows={6} />
      ) : reports.data.total === 0 ? (
        <EmptyState
          title="No reports in this period"
          description="Try a longer time range, or check the domain's setup status."
        />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs p-2">
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Reporter</TableHead>
                  <TableHead>Domain</TableHead>
                  <TableHead>Period (UTC)</TableHead>
                  <TableHead>Policy</TableHead>
                  <TableHead className="text-right">Messages</TableHead>
                  <TableHead className="text-right">DMARC pass</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {reports.data.items.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell>
                      <Link href={`/reports/${r.id}`} className="font-medium hover:underline">
                        {r.reporter_org}
                      </Link>
                      <div className="max-w-56 truncate text-xs text-muted-foreground" title={r.external_report_id}>
                        {r.external_report_id}
                      </div>
                    </TableCell>
                    <TableCell>{r.domain_name}</TableCell>
                    <TableCell className="whitespace-nowrap">
                      {formatDate(r.date_begin)}
                      {formatDate(r.date_end) !== formatDate(r.date_begin) && ` – ${formatDate(r.date_end)}`}
                    </TableCell>
                    <TableCell>p={r.policy_p}</TableCell>
                    <TableCell className="text-right tabular-nums">{formatExact(r.messages)}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatPercent(ratio(r.dmarc_pass, r.messages))}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pagination page={page} pageSize={PAGE_SIZE} total={reports.data.total} onPage={setPage} />
        </div>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <ReportsPage />
    </RequireOrg>
  );
}
