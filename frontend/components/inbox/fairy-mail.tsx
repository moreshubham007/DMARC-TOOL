import { cn } from "@/lib/utils";

/** An envelope with fairy wings, for the inbox's empty spaces. */
export function FairyMail({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 220 150" className={cn("fairy-float", className)} aria-hidden>
      {/* Wings, the right one the left one mirrored. */}
      {["", "translate(220 0) scale(-1 1)"].map((side) => (
        <g key={side} transform={side || undefined}>
          <path d="M72 78C40 20 2 14 8 46c4 24 34 38 64 40Z" fill="var(--metric-pink)" opacity="0.22" />
          <path d="M72 84C42 84 16 100 26 118c9 15 36 2 46-20Z" fill="var(--metric-teal)" opacity="0.25" />
        </g>
      ))}
      <rect x="60" y="48" width="100" height="70" rx="10" className="fill-card" />
      <rect
        x="60"
        y="48"
        width="100"
        height="70"
        rx="10"
        className="fill-primary/12 stroke-primary"
        strokeWidth="2.5"
      />
      <path
        d="M63 52l40 33a11 11 0 0 0 14 0l40-33"
        className="fill-primary/15 stroke-primary"
        strokeWidth="2.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* Sparkles: [x, y, size, colour] */}
      {(
        [
          [110, 22, 11, "var(--status-warning)"],
          [152, 28, 6, "var(--metric-pink)"],
          [70, 30, 6, "var(--metric-blue)"],
          [178, 128, 7, "var(--metric-teal)"],
        ] as const
      ).map(([x, y, r, color]) => (
        <path
          key={x}
          transform={`translate(${x} ${y}) scale(${r})`}
          d="M0-1Q.15-.15 1 0 .15.15 0 1-.15.15-1 0-.15-.15 0-1Z"
          fill={color}
        />
      ))}
    </svg>
  );
}
