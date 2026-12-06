"use client";

import { RequireOrg } from "@/components/app-shell";
import { Pagination } from "@/components/common";
import { useFilters } from "@/components/filter-bar";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useApi } from "@/hooks/use-api";
import { formatBytes, formatDateTime, humanize } from "@/lib/format";
import type { IngestionLog, Page } from "@/lib/types";

const PAGE_SIZE = 25;
const STATUSES = ["extracted", "duplicate", "quarantined", "rejected", "failed", "received"];
const ALL = "all";

function IngestionPage() {
  const { page, setPage, params, update } = useFilters();
  const status = params.get("status");
  const logs = useApi<Page<IngestionLog>>("/ingestion/logs", { page, page_size: PAGE_SIZE, status });

  return (
    <>
      <PageHeader
        title="Ingestion"
        description="Report emails received for your domains and what happened to each attachment."
      />
      <Select value={status ?? ALL} onValueChange={(v) => update({ status: v === ALL ? null : v, page: null })}>
        <SelectTrigger className="w-48" aria-label="Status">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All statuses</SelectItem>
          {STATUSES.map((s) => (
            <SelectItem key={s} value={s}>
              {humanize(s)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {logs.error ? (
        <ErrorState error={logs.error} onRetry={logs.reload} />
      ) : !logs.data ? (
        <LoadingState rows={6} />
      ) : logs.data.total === 0 ? (
        <EmptyState title="No report emails yet" description="Emails appear here as soon as receivers send reports to your addresses." />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs p-2">
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Received</TableHead>
                  <TableHead>Domain</TableHead>
                  <TableHead>Sender</TableHead>
                  <TableHead>Email status</TableHead>
                  <TableHead>Attachments</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {logs.data.items.map((log) => (
                  <TableRow key={log.id} className="align-top">
                    <TableCell className="whitespace-nowrap">{formatDateTime(log.received_at)}</TableCell>
                    <TableCell>{log.domain_name ?? "–"}</TableCell>
                    <TableCell className="break-all">{log.sender ?? "–"}</TableCell>
                    <TableCell>
                      {humanize(log.status)}
                      {log.error_code && <div className="text-xs text-muted-foreground">{humanize(log.error_code)}</div>}
                    </TableCell>
                    <TableCell>
                      {log.attachments.length === 0 ? (
                        <span className="text-muted-foreground">None</span>
                      ) : (
                        <ul className="space-y-1 text-xs">
                          {log.attachments.map((a, i) => (
                            <li key={i}>
                              <span className="font-medium">{a.filename ?? "(unnamed)"}</span>{" "}
                              <span className="text-muted-foreground">{formatBytes(a.size_bytes)}</span> ·{" "}
                              {humanize(a.status)}
                              {a.reports > 0 && ` · ${a.reports} report${a.reports === 1 ? "" : "s"}`}
                              {(a.rejection_reason || a.job_error_code) && (
                                <span className="text-muted-foreground">
                                  {" "}
                                  ({humanize(a.job_error_code ?? a.rejection_reason)})
                                </span>
                              )}
                            </li>
                          ))}
                        </ul>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pagination page={page} pageSize={PAGE_SIZE} total={logs.data.total} onPage={setPage} />
        </div>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <IngestionPage />
    </RequireOrg>
  );
}
