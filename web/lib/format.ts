// Display helpers shared by several pages.

/** 45500 -> "Rp 45.500" (Indonesian locale uses "." as the thousands separator). */
export function formatMoney(value: number | null | undefined, currency = "IDR"): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  try {
    return new Intl.NumberFormat("id-ID", {
      style: "currency",
      currency,
      maximumFractionDigits: currency === "IDR" ? 0 : 2,
    }).format(value);
  } catch {
    // Unknown currency code: fall back to a plain number.
    return `${currency} ${value.toLocaleString("id-ID")}`;
  }
}

export function formatPct(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `${Math.round(value * 100)}%`;
}

export function formatDate(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

/** Confidence band used for colours everywhere: ≥0.9 high, 0.7–0.9 medium, <0.7 low. */
export function confidenceBand(c: number | null | undefined): "high" | "medium" | "low" {
  if (c === null || c === undefined) return "low";
  if (c >= 0.9) return "high";
  if (c >= 0.7) return "medium";
  return "low";
}
