import { File, FileArchive, FileSpreadsheet, FileText, ImageIcon, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { AI_LABELS } from "@/lib/format";
import type { AiLabel } from "@/lib/types";
import { cn } from "@/lib/utils";

export const LABEL_COLORS: Record<AiLabel, string> = {
  interested: "var(--status-good)",
  not_interested: "var(--status-critical)",
  meeting_request: "var(--series-pass)",
  question: "var(--metric-blue)",
  out_of_office: "var(--status-warning)",
  unsubscribe: "var(--metric-pink)",
  auto_reply: "var(--viz-axis)",
  other: "var(--viz-axis)",
};

/** `color` as a light fill, with the text in the page's own colour so it stays readable. */
export const tint = (color: string, percent = 16) => `color-mix(in oklab, ${color} ${percent}%, transparent)`;

export function AiLabelBadge({ label }: { label: AiLabel }) {
  const color = LABEL_COLORS[label];
  return (
    <Badge variant="outline" className="shrink-0" style={{ background: tint(color), borderColor: tint(color, 40) }}>
      {AI_LABELS[label]}
    </Badge>
  );
}

const AVATAR_COLORS = [
  "var(--series-pass)",
  "var(--metric-teal)",
  "var(--metric-pink)",
  "var(--metric-blue)",
  "var(--status-warning)",
];

function initials(name: string): string {
  const words = name.split(/[\s@._-]+/).filter(Boolean);
  return ((words[0]?.[0] ?? "?") + (words.length > 1 && !name.includes("@") ? words.at(-1)![0] : "")).toUpperCase();
}

/** Always the same colour for the same address. */
export function senderColor(key: string): string {
  let hash = 0;
  for (const char of key.toLowerCase()) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return AVATAR_COLORS[hash % AVATAR_COLORS.length];
}

/** The sender's initials, in the sender's colour. */
export function Avatar({ name, address, className }: { name: string; address: string | null; className: string }) {
  const color = senderColor(address ?? name);
  return (
    <span
      aria-hidden
      className={cn("flex shrink-0 items-center justify-center rounded-full font-semibold", className)}
      style={{ background: `linear-gradient(135deg, ${tint(color, 36)}, ${tint(color, 14)})`, color: `color-mix(in oklab, ${color} 65%, var(--foreground))` }}
    >
      {initials(name)}
    </span>
  );
}

/** An attachment's icon and colour, by its content type. */
function fileLook(type: string): [LucideIcon, string] {
  if (type.startsWith("image/")) return [ImageIcon, "var(--metric-pink)"];
  if (/sheet|excel|csv/.test(type)) return [FileSpreadsheet, "var(--metric-teal)"];
  if (type.includes("pdf")) return [FileText, "var(--status-critical)"];
  if (/word|^text\//.test(type)) return [FileText, "var(--metric-blue)"];
  if (/zip|compressed|x-tar/.test(type)) return [FileArchive, "var(--status-warning)"];
  return [File, "var(--series-pass)"];
}

/** The icon beside a view's or dialog's title. */
export function TitleIcon({ icon: Icon, color }: { icon: LucideIcon; color: string }) {
  return (
    <span
      aria-hidden
      className="flex size-9 shrink-0 items-center justify-center rounded-xl"
      style={{ background: tint(color), color }}
    >
      <Icon className="size-4.5" />
    </span>
  );
}

export function FileTile({ type }: { type: string }) {
  const [Icon, color] = fileLook(type);
  return (
    <span
      aria-hidden
      className="flex size-9 shrink-0 items-center justify-center rounded-lg"
      style={{ background: tint(color), color }}
    >
      <Icon className="size-4.5" />
    </span>
  );
}
