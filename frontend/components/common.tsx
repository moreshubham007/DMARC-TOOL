"use client";

import { Check, ChevronLeft, ChevronRight, Copy, Mail, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { formatExact } from "@/lib/format";
import type { Sender } from "@/lib/types";
import { cn } from "@/lib/utils";

/** The product's logo mark. Size it with a size-* class; the icon scales with it. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "flex size-7 shrink-0 items-center justify-center rounded-md bg-primary text-primary-foreground shadow-sm",
        className,
      )}
    >
      <Mail className="size-[55%]" aria-hidden />
    </span>
  );
}

export function CopyButton({ value, label = "Copy" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Copy failed. Select the text and copy it manually.");
    }
  }
  return (
    <Button type="button" variant="outline" size="sm" onClick={copy} aria-label={label}>
      {copied ? <Check /> : <Copy />}
      {copied ? "Copied" : label}
    </Button>
  );
}

/** A sending service's name and kind; its reverse-DNS hostname shows on hover. */
export function SenderName({ sender }: { sender: Sender }) {
  if (!sender.name) return <span className="text-sm text-muted-foreground">Not identified</span>;
  return (
    <div className="min-w-0">
      <div className="truncate font-medium" title={sender.hostname ?? undefined}>
        {sender.name}
      </div>
      {sender.category && <div className="truncate text-xs text-muted-foreground">{sender.category}</div>}
    </div>
  );
}

export function CodeValue({ value }: { value: string }) {
  return (
    <code className="block break-all rounded-md border bg-muted px-3 py-2 font-mono text-sm">
      {value}
    </code>
  );
}

export function Pagination({
  page,
  pageSize,
  total,
  onPage,
}: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (page: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (total === 0) return null;
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(total, page * pageSize);
  return (
    <nav
      aria-label="Pagination"
      className="flex items-center justify-between gap-2 pt-3 text-sm text-muted-foreground"
    >
      <span>
        {formatExact(first)}–{formatExact(last)} of {formatExact(total)}
      </span>
      <div className="flex items-center gap-1">
        <Button
          variant="outline"
          size="sm"
          disabled={page <= 1}
          onClick={() => onPage(page - 1)}
          aria-label="Previous page"
        >
          <ChevronLeft />
        </Button>
        <span className="px-2">
          Page {page} of {pages}
        </span>
        <Button
          variant="outline"
          size="sm"
          disabled={page >= pages}
          onClick={() => onPage(page + 1)}
          aria-label="Next page"
        >
          <ChevronRight />
        </Button>
      </div>
    </nav>
  );
}

/** Stat tile: label · value · optional secondary line (sentence case, no trailing colon). */
export function StatTile({
  label,
  value,
  detail,
  icon: Icon,
  color,
}: {
  label: string;
  value: string;
  detail?: React.ReactNode;
  icon?: LucideIcon;
  color?: string; // a CSS colour: tints the tile and fills the icon's badge
}) {
  return (
    <div
      className={cn(
        "rounded-xl border bg-card p-4 shadow-xs transition-[transform,box-shadow] duration-200 hover:-translate-y-0.5 hover:shadow-md",
        color &&
          "border-[color-mix(in_oklab,var(--tone)_30%,var(--card))] bg-[linear-gradient(135deg,color-mix(in_oklab,var(--tone)_16%,var(--card)),var(--card))]",
      )}
      style={color ? ({ "--tone": color } as React.CSSProperties) : undefined}
    >
      <p className="flex items-center justify-between gap-2 text-sm text-muted-foreground">
        {label}
        {Icon && (
          <span className={cn(color && "rounded-lg bg-(--tone) p-1.5 text-white")}>
            <Icon className="size-4" aria-hidden />
          </span>
        )}
      </p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      {detail && <p className="mt-1 text-xs text-muted-foreground">{detail}</p>}
    </div>
  );
}

/** Single-value meter: fill = the share, track = a lighter step of the same hue. */
export function Meter({
  label,
  value,
  total,
  hint,
  color = "var(--series-pass)",
}: {
  label: string;
  value: number;
  total: number;
  hint?: string;
  color?: string;
}) {
  const share = total > 0 ? value / total : 0;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2 text-sm">
        <span>{label}</span>
        <span className="tabular-nums">
          <span className="font-medium">{(share * 100).toFixed(1)}%</span>
          <span className="text-muted-foreground"> · {formatExact(value)} msgs</span>
        </span>
      </div>
      <div
        className="mt-1.5 h-2 w-full overflow-hidden rounded-full"
        style={{ background: `color-mix(in oklab, ${color} 15%, transparent)` }}
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(share * 100)}
      >
        <div className="bar-grow h-full rounded-full" style={{ width: `${share * 100}%`, background: color }} />
      </div>
      {hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}
