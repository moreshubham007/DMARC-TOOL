import type { AiLabel, AiProvider, Currency } from "@/lib/types";

const integer = new Intl.NumberFormat("en-US");
const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

/** Full under 10,000, compact above (1,284 / 12.9K / 4.2M). */
export function formatCount(value: number): string {
  return Math.abs(value) < 10_000 ? integer.format(value) : compact.format(value);
}

export function formatExact(value: number): string {
  return integer.format(value);
}

export function formatPercent(rate: number | null | undefined, digits = 1): string {
  if (rate === null || rate === undefined || Number.isNaN(rate)) return "–";
  return `${(rate * 100).toFixed(digits)}%`;
}

export function ratio(part: number, whole: number): number | null {
  return whole > 0 ? part / whole : null;
}

/** Report dates are UTC days; always show them as UTC so every user sees the same day. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
    timeZoneName: "short",
  });
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** "member.invited" / "duplicate_message" -> "Member invited". Audit actions use dots
 * as a namespace separator (resource.action); other codes use underscores only. */
export function humanize(code: string | null | undefined): string {
  if (!code) return "–";
  const text = code.replace(/[._:]/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Format an integer amount of minor units (paise) as currency. Input is never a float. */
export function formatMoney(minor: number, currency = "INR"): string {
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency,
    minimumFractionDigits: minor % 100 === 0 ? 0 : 2,
  }).format(minor / 100);
}

export const CURRENCIES: readonly Currency[] = ["INR", "USD"];
export const CURRENCY_SYMBOL: Record<Currency, string> = { INR: "₹", USD: "$" };

/** Every price of a plan, e.g. "₹999 · $12". */
export function formatPrices(prices: Partial<Record<Currency, number>>): string {
  return CURRENCIES.flatMap((c) => {
    const minor = prices[c];
    return minor === undefined ? [] : [formatMoney(minor, c)];
  }).join(" · ");
}

/** A plan limit: null means unlimited. `one` is the unit for exactly 1, e.g. "domain". */
export function formatLimit(value: number | null, unit = "", one = unit): string {
  if (value === null) return "Unlimited";
  return `${formatCount(value)}${unit ? ` ${value === 1 ? one : unit}` : ""}`;
}

/** A plan limit as a line of its own: "3 domains", "1 domain", "Unlimited domains". */
export function limitLine(value: number | null, unit: string, one = unit): string {
  return value === null ? `Unlimited ${unit}` : formatLimit(value, unit, one);
}

// Each one's API terms say it doesn't train on data sent through its API.
export const AI_PROVIDERS: Record<AiProvider, string> = {
  anthropic: "Anthropic (Claude)",
  openai: "OpenAI",
  xai: "xAI (Grok)",
  groq: "Groq",
};
export const DEFAULT_AI_MODEL: Partial<Record<AiProvider, string>> = { anthropic: "claude-sonnet-5-5" };

export const AI_LABELS: Record<AiLabel, string> = {
  interested: "Interested",
  not_interested: "Not interested",
  meeting_request: "Meeting request",
  question: "Question",
  out_of_office: "Out of office",
  unsubscribe: "Unsubscribe",
  auto_reply: "Auto-reply / bounce",
  other: "Other",
};
