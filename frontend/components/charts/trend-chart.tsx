"use client";

import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatCount, formatExact, formatPercent, ratio } from "@/lib/format";
import type { TrendPoint } from "@/lib/types";

// Validated categorical slots 1-2 (see globals.css); identity also carried by the legend.
const SERIES = [
  { key: "dmarc_pass", label: "DMARC pass", color: "var(--series-pass)" },
  { key: "dmarc_fail", label: "DMARC fail", color: "var(--series-fail)" },
] as const;

function dayLabel(iso: string, interval: "day" | "week"): string {
  const date = new Date(`${iso}T00:00:00Z`);
  const text = date.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  return interval === "week" ? `Week of ${text}` : text;
}

function ChartTooltip({
  active,
  payload,
  interval,
}: {
  active?: boolean;
  payload?: ReadonlyArray<{ payload?: unknown }>;
  interval: "day" | "week";
}) {
  const point = payload?.[0]?.payload as TrendPoint | undefined;
  if (!active || !point) return null;
  return (
    <div className="min-w-44 rounded-md border bg-popover px-3 py-2 text-sm shadow-md">
      <p className="mb-1 text-xs text-muted-foreground">{dayLabel(point.date, interval)}</p>
      {SERIES.map((s) => (
        <div key={s.key} className="flex items-center gap-2">
          <span className="h-0.5 w-3 rounded" style={{ background: s.color }} aria-hidden />
          <span className="font-semibold tabular-nums">{formatExact(point[s.key])}</span>
          <span className="text-muted-foreground">{s.label}</span>
        </div>
      ))}
      <p className="mt-1 border-t pt-1 text-xs text-muted-foreground">
        {formatExact(point.messages)} messages · {formatPercent(ratio(point.dmarc_pass, point.messages))}{" "}
        pass
      </p>
    </div>
  );
}

export function TrendChart({
  points,
  interval,
}: {
  points: TrendPoint[];
  interval: "day" | "week";
}) {
  const [showTable, setShowTable] = useState(false);

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <ul className="flex gap-4 text-sm" aria-label="Legend">
          {SERIES.map((s) => (
            <li key={s.key} className="flex items-center gap-1.5">
              <span className="size-2.5 rounded-[2px]" style={{ background: s.color }} aria-hidden />
              {s.label}
            </li>
          ))}
        </ul>
        <Button variant="ghost" size="sm" onClick={() => setShowTable((v) => !v)}>
          {showTable ? "Show chart" : "Show table"}
        </Button>
      </div>

      {showTable ? (
        <div className="max-h-80 overflow-auto rounded-md border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{interval === "week" ? "Week of" : "Day"}</TableHead>
                <TableHead className="text-right">Messages</TableHead>
                <TableHead className="text-right">DMARC pass</TableHead>
                <TableHead className="text-right">DMARC fail</TableHead>
                <TableHead className="text-right">Pass rate</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {points.map((p) => (
                <TableRow key={p.date}>
                  <TableCell>{dayLabel(p.date, "day")}</TableCell>
                  <TableCell className="text-right tabular-nums">{formatExact(p.messages)}</TableCell>
                  <TableCell className="text-right tabular-nums">{formatExact(p.dmarc_pass)}</TableCell>
                  <TableCell className="text-right tabular-nums">{formatExact(p.dmarc_fail)}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatPercent(ratio(p.dmarc_pass, p.messages))}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div
          className="h-64 w-full"
          role="img"
          aria-label="Messages per day, split into DMARC pass and DMARC fail. Use Show table for the values."
        >
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={points} margin={{ top: 4, right: 4, bottom: 0, left: 0 }} barCategoryGap="20%">
              <CartesianGrid vertical={false} stroke="var(--viz-grid)" strokeWidth={1} />
              <XAxis
                dataKey="date"
                tickFormatter={(v: string) => dayLabel(v, "day")}
                tick={{ fill: "var(--viz-axis)", fontSize: 12 }}
                tickLine={false}
                axisLine={{ stroke: "var(--viz-grid)" }}
                minTickGap={24}
              />
              <YAxis
                allowDecimals={false}
                tickFormatter={(v: number) => formatCount(v)}
                tick={{ fill: "var(--viz-axis)", fontSize: 12 }}
                tickLine={false}
                axisLine={false}
                width={48}
              />
              <Tooltip
                cursor={{ fill: "var(--muted)", opacity: 0.6 }}
                content={({ active, payload }) => (
                  <ChartTooltip active={active} payload={payload} interval={interval} />
                )}
              />
              {/* Stroke in the card color = the 2px surface gap between stacked segments. */}
              <Bar
                dataKey="dmarc_pass"
                stackId="messages"
                fill="var(--series-pass)"
                stroke="var(--card)"
                strokeWidth={2}
                maxBarSize={24}
                isAnimationActive={false}
              />
              <Bar
                dataKey="dmarc_fail"
                stackId="messages"
                fill="var(--series-fail)"
                stroke="var(--card)"
                strokeWidth={2}
                radius={[4, 4, 0, 0]}
                maxBarSize={24}
                isAnimationActive={false}
              />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  );
}
