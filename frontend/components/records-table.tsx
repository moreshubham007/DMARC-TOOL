"use client";

import Link from "next/link";

import { PassFailBadge, StatusBadge } from "@/components/status";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatDate, formatExact, humanize } from "@/lib/format";
import type { AuthResult, DmarcRecord, SourceRecord } from "@/lib/types";
import { CheckCircle2, MinusCircle } from "lucide-react";

function AuthResults({ results }: { results: AuthResult[] }) {
  if (results.length === 0) return <span className="text-muted-foreground">–</span>;
  return (
    <ul className="space-y-0.5 text-xs">
      {results.map((r, i) => (
        <li key={i} className="flex flex-wrap items-center gap-1">
          <span className="font-medium uppercase">{r.method}</span>
          <span className="break-all">{r.domain || "–"}</span>
          {r.selector && <span className="text-muted-foreground">({r.selector})</span>}
          <span>{r.result}</span>
          {r.aligned !== null && (
            <StatusBadge tone={r.aligned ? "good" : "neutral"} icon={r.aligned ? CheckCircle2 : MinusCircle}>
              {r.aligned ? "aligned" : "not aligned"}
            </StatusBadge>
          )}
        </li>
      ))}
    </ul>
  );
}

export function RecordsTable({
  records,
  showReport = false,
}: {
  records: (DmarcRecord | SourceRecord)[];
  showReport?: boolean;
}) {
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            {showReport ? <TableHead>Report</TableHead> : <TableHead>Source IP</TableHead>}
            <TableHead className="text-right">Messages</TableHead>
            <TableHead>From</TableHead>
            <TableHead>DMARC</TableHead>
            <TableHead>Aligned DKIM / SPF</TableHead>
            <TableHead>Disposition</TableHead>
            <TableHead>Raw results</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {records.map((r) => (
            <TableRow key={r.id} className="align-top">
              <TableCell>
                {showReport && "report_id" in r ? (
                  <>
                    <Link href={`/reports/${r.report_id}`} className="font-medium hover:underline">
                      {r.reporter_org}
                    </Link>
                    <div className="text-xs text-muted-foreground">
                      {r.domain_name} · {formatDate(r.date_begin)}
                    </div>
                  </>
                ) : (
                  <Link href={`/sources/${encodeURIComponent(r.source_ip)}`} className="font-mono text-sm hover:underline">
                    {r.source_ip}
                  </Link>
                )}
              </TableCell>
              <TableCell className="text-right tabular-nums">{formatExact(r.message_count)}</TableCell>
              <TableCell className="break-all">{r.header_from}</TableCell>
              <TableCell>
                <PassFailBadge pass={r.dmarc_pass} />
              </TableCell>
              <TableCell className="space-y-1">
                <PassFailBadge pass={r.eval_dkim === null ? null : r.eval_dkim === "pass"} label="DKIM" />{" "}
                <PassFailBadge pass={r.eval_spf === null ? null : r.eval_spf === "pass"} label="SPF" />
              </TableCell>
              <TableCell>
                {humanize(r.disposition)}
                {r.override_reasons.map((o, i) => (
                  <div key={i} className="text-xs text-muted-foreground">
                    Override: {humanize(o.type)}
                    {o.comment ? ` (${o.comment})` : ""}
                  </div>
                ))}
              </TableCell>
              <TableCell>
                <AuthResults results={r.auth_results} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
