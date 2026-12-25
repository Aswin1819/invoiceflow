import { confidenceBand, formatPct } from "@/lib/format";
import { cn } from "@/lib/utils";

const FILL = { high: "bg-success", medium: "bg-warning", low: "bg-danger" } as const;
const WORD = { high: "high", medium: "medium", low: "low" } as const;

/** Bar + percentage. Colour bands: ≥90% green, 70–90% amber, <70% red. */
export function ConfidenceBar({ value }: { value: number | null | undefined }) {
  const band = confidenceBand(value);
  const pct = value === null || value === undefined ? 0 : Math.round(value * 100);
  return (
    <span className="inline-flex items-center gap-2" title={`Confidence ${formatPct(value)} (${WORD[band]})`}>
      <span className="h-1.5 w-12 overflow-hidden rounded-full bg-muted" aria-hidden>
        <span className={cn("block h-full rounded-full", FILL[band])} style={{ width: `${pct}%` }} />
      </span>
      <span className="w-9 text-xs text-muted-foreground tabular-nums">{formatPct(value)}</span>
    </span>
  );
}

/** Short reason tags, e.g. "no citation" or "lines do not add up". */
export function Chips({ items }: { items: string[] }) {
  if (!items.length) return null;
  return (
    <span className="flex flex-wrap gap-1">
      {items.map((r, i) => (
        <span key={i} className="rounded-md bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
          {r}
        </span>
      ))}
    </span>
  );
}
