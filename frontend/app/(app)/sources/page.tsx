"use client";

import Link from "next/link";

import { RequireOrg } from "@/components/app-shell";
import { Pagination, SenderName } from "@/components/common";
import { FilterBar, useFilters } from "@/components/filter-bar";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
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
import { formatDate, formatExact, formatPercent } from "@/lib/format";
import type { Page, SourceSummary } from "@/lib/types";

const PAGE_SIZE = 25;

function SourcesPage() {
  const { filters, page, setPage, params, update } = useFilters();
  const onlyFailing = params.get("failing") === "1";
  const sources = useApi<Page<SourceSummary>>("/sources", {
    ...periodQuery(filters),
    page,
    page_size: PAGE_SIZE,
    only_failing: onlyFailing,
  });
  const qs = filterQueryString(filters);

  return (
    <>
      <PageHeader
        title="Sending sources"
        description="Who sent mail using your domains, as seen by receivers. Senders are named from their servers' reverse DNS."
      />
      <FilterBar>
        <Button
          variant={onlyFailing ? "secondary" : "outline"}
          size="sm"
          aria-pressed={onlyFailing}
          onClick={() => update({ failing: onlyFailing ? null : "1", page: null })}
        >
          Only sources with failures
        </Button>
      </FilterBar>
      {sources.error ? (
        <ErrorState error={sources.error} onRetry={sources.reload} />
      ) : !sources.data ? (
        <LoadingState rows={6} />
      ) : sources.data.total === 0 ? (
        <EmptyState title={onlyFailing ? "No failing sources in this period" : "No sending sources in this period"} />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs p-2">
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Sender</TableHead>
                  <TableHead>Source IP</TableHead>
                  <TableHead className="text-right">Messages</TableHead>
                  <TableHead className="text-right">DMARC pass</TableHead>
                  <TableHead className="text-right">Failed</TableHead>
                  <TableHead className="text-right">Reports</TableHead>
                  <TableHead>Last seen</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {sources.data.items.map((s) => (
                  <TableRow key={s.source_ip}>
                    <TableCell className="max-w-64">
                      <SenderName sender={s.sender} />
                    </TableCell>
                    <TableCell className="font-mono text-sm">
                      <Link href={`/sources/${encodeURIComponent(s.source_ip)}${qs}`} className="hover:underline">
                        {s.source_ip}
                      </Link>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{formatExact(s.messages)}</TableCell>
                    <TableCell className="text-right tabular-nums">{formatPercent(s.dmarc_pass_rate)}</TableCell>
                    <TableCell className="text-right tabular-nums">{formatExact(s.dmarc_fail)}</TableCell>
                    <TableCell className="text-right tabular-nums">{formatExact(s.reports)}</TableCell>
                    <TableCell className="whitespace-nowrap">{formatDate(s.last_seen)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pagination page={page} pageSize={PAGE_SIZE} total={sources.data.total} onPage={setPage} />
        </div>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <SourcesPage />
    </RequireOrg>
  );
}
