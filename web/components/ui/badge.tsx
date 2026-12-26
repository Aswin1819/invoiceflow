import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export type Tone = "success" | "warning" | "danger" | "info" | "neutral" | "primary";

const TONES: Record<Tone, string> = {
  success: "bg-success-soft text-success ring-success/25",
  warning: "bg-warning-soft text-warning ring-warning/25",
  danger: "bg-danger-soft text-danger ring-danger/25",
  info: "bg-info-soft text-info ring-info/25",
  neutral: "bg-muted text-muted-foreground ring-border",
  primary: "bg-primary-soft text-primary ring-primary/25",
};

export function Badge({
  tone = "neutral",
  children,
  className,
}: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

/** Plain-language label and colour for every document, match and line status the API returns. */
const STATUS: Record<string, { label: string; tone: Tone }> = {
  received: { label: "Received", tone: "neutral" },
  needs_review: { label: "Needs review", tone: "warning" },
  exception: { label: "Exception", tone: "danger" },
  duplicate: { label: "Possible duplicate", tone: "warning" },
  pending_approval: { label: "Awaiting manager", tone: "info" },
  credit_note: { label: "Credit note", tone: "info" },
  approved: { label: "Approved", tone: "success" },
  exported: { label: "Exported", tone: "info" },
  rejected: { label: "Rejected", tone: "neutral" },
  matched: { label: "Matched", tone: "success" },
  mismatch: { label: "Mismatch", tone: "danger" },
  no_po: { label: "No PO found", tone: "warning" },
  pending: { label: "Pending", tone: "neutral" },
  ok: { label: "OK", tone: "success" },
  price_mismatch: { label: "Price differs", tone: "danger" },
  qty_over_received: { label: "More than received", tone: "danger" },
  not_on_po: { label: "Not on PO", tone: "danger" },
};

export function statusLabel(value: string | null | undefined): string {
  if (!value) return "Unknown";
  return STATUS[value]?.label ?? value.replace(/_/g, " ");
}

export function StatusBadge({ value }: { value: string | null | undefined }) {
  const tone = (value && STATUS[value]?.tone) || "neutral";
  return <Badge tone={tone}>{statusLabel(value)}</Badge>;
}
