/**
 * Shared time-range and domain filters, stored in the URL (?days=30&domain=<id>) so they
 * stay consistent across dashboard, reports and sources, and survive reloads and links.
 */

export const PERIOD_PRESETS = [
  { days: 7, label: "Last 7 days" },
  { days: 30, label: "Last 30 days" },
  { days: 90, label: "Last 90 days" },
  { days: 365, label: "Last 12 months" },
] as const;

export const DEFAULT_DAYS = 30;

export interface Filters {
  days: number;
  domainId: string | null;
}

export function readFilters(params: URLSearchParams): Filters {
  const days = Number(params.get("days"));
  return {
    days: PERIOD_PRESETS.some((p) => p.days === days) ? days : DEFAULT_DAYS,
    domainId: params.get("domain") || null,
  };
}

function isoDay(date: Date): string {
  return date.toISOString().slice(0, 10);
}

/** Inclusive UTC day range ending today, as the API expects (start/end=YYYY-MM-DD). */
export function periodQuery(filters: Filters): {
  start: string;
  end: string;
  domain_id: string | null;
} {
  const end = new Date();
  const start = new Date(end);
  start.setUTCDate(end.getUTCDate() - (filters.days - 1));
  return { start: isoDay(start), end: isoDay(end), domain_id: filters.domainId };
}

/** Keep the current filters when linking between analytics pages. */
export function filterQueryString(filters: Filters): string {
  const params = new URLSearchParams();
  if (filters.days !== DEFAULT_DAYS) params.set("days", String(filters.days));
  if (filters.domainId) params.set("domain", filters.domainId);
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}
