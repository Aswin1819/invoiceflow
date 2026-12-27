// Display helpers shared by several pages.

/** 45500 -> "Rp 45.500" (Indonesian style: "." groups thousands); 4905 SGD -> "SGD 4,905.00".
 * Rupiah keeps the local style the team reads every day; other currencies use the
 * international style, so an SGD amount never shows a comma as its decimal point. */
export function formatMoney(value: number | null | undefined, currency = "IDR"): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const locale = currency === "IDR" ? "id-ID" : "en-US";
  try {
    return new Intl.NumberFormat(locale, {
      style: "currency",
      currency,
      // Rupiah is shown without its (unused) cents; other currencies keep their ISO
      // decimals, so a Kuwaiti dinar amount shows all three (KWD 1.255).
      ...(currency === "IDR" ? { maximumFractionDigits: 0 } : {}),
    }).format(value);
  } catch {
    // Unknown currency code: fall back to a plain number.
    return `${currency} ${value.toLocaleString(locale)}`;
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
