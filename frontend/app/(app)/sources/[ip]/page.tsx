"use client";

import { useParams } from "next/navigation";

import { AiExplanationCard } from "@/components/ai-explanation";
import { RequireOrg } from "@/components/app-shell";
import { Pagination, StatTile } from "@/components/common";
import { FilterBar, useFilters } from "@/components/filter-bar";
import { RecordsTable } from "@/components/records-table";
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
import { formatCount, formatExact, formatPercent, ratio } from "@/lib/format";
import type { Breakdown, SourceDetail } from "@/lib/types";

const PAGE_SIZE = 25;

function BreakdownTable({ rows, label }: { rows: Breakdown[]; label: string }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{label}</TableHead>
          <TableHead className="text-right">Messages</TableHead>
          <TableHead className="text-right">DMARC pass</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={row.key}>
            <TableCell className="break-all">{row.key}</TableCell>
            <TableCell className="text-right tabular-nums">{formatExact(row.messages)}</TableCell>
            <TableCell className="text-right tabular-nums">{formatPercent(ratio(row.dmarc_pass, row.messages))}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function SourceDetailPage() {
  const ip = decodeURIComponent(useParams<{ ip: string }>().ip);
  const { filters, page, setPage } = useFilters();
  const source = useApi<SourceDetail>(`/sources/${encodeURIComponent(ip)}`, {
    ...periodQuery(filters),
    page,
    page_size: PAGE_SIZE,
  });

  return (
    <>
      <PageHeader
        title={ip}
        description={
          source.data?.sender.name
            ? `${source.data.sender.name}${source.data.sender.hostname ? ` (${source.data.sender.hostname})` : ""}. Everything receivers reported about mail from this IP address.`
            : "Everything receivers reported about mail from this IP address."
        }
      />
      <FilterBar />
      {source.error ? (
        <ErrorState error={source.error} onRetry={source.reload} />
      ) : !source.data ? (
        <LoadingState rows={6} />
      ) : source.data.summary.messages === 0 ? (
        <EmptyState title="No messages from this IP in this period" />
      ) : (
        <>
          <section className="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-label="Source summary">
            <StatTile label="Messages" value={formatCount(source.data.summary.messages)} />
            <StatTile label="DMARC pass rate" value={formatPercent(source.data.summary.dmarc_pass_rate)} />
            <StatTile
              label="DKIM aligned pass"
              value={formatPercent(ratio(source.data.summary.dkim_aligned_pass, source.data.summary.messages))}
            />
            <StatTile
              label="SPF aligned pass"
              value={formatPercent(ratio(source.data.summary.spf_aligned_pass, source.data.summary.messages))}
            />
          </section>
          <AiExplanationCard kind="source" subject={ip} />
          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>From domains</CardTitle>
                <CardDescription>Header From domains this IP sent as.</CardDescription>
              </CardHeader>
              <CardContent>
                <BreakdownTable rows={source.data.header_from} label="From domain" />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Reporters</CardTitle>
                <CardDescription>Mailbox providers that saw this IP.</CardDescription>
              </CardHeader>
              <CardContent>
                <BreakdownTable rows={source.data.reporters} label="Reporter" />
              </CardContent>
            </Card>
          </div>
          <Card>
            <CardHeader>
              <CardTitle>Records</CardTitle>
            </CardHeader>
            <CardContent>
              <RecordsTable records={source.data.records.items} showReport />
              <Pagination page={page} pageSize={PAGE_SIZE} total={source.data.records.total} onPage={setPage} />
            </CardContent>
          </Card>
        </>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <SourceDetailPage />
    </RequireOrg>
  );
}
