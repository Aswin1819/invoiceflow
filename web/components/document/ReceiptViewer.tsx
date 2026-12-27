"use client";
// The receipt image with one highlight box per cited field or line item.
import { useState } from "react";
import { confidenceBand } from "@/lib/format";
import { cn } from "@/lib/utils";

export type Highlight = {
  key: string; // e.g. "field:total" or "line:2"; shared with the tables for hover-linking
  label: string;
  bbox: [number, number, number, number];
  confidence: number;
};

type Props = {
  src: string | null; // an object URL (the API serves images only with an access token); null while loading
  // Pixel size reported by the backend; used until the image loads and its natural size is known.
  width: number;
  height: number;
  highlights: Highlight[];
  activeKey: string | null;
  onHover: (key: string | null) => void;
  onSelect: (key: string) => void;
};

const BOX = {
  high: "border-success bg-success/10",
  medium: "border-warning bg-warning/15",
  low: "border-danger bg-danger/15",
} as const;

export default function ReceiptViewer({ src, width, height, highlights, activeKey, onHover, onSelect }: Props) {
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);
  // bbox values are in original image pixels. Percentages of the natural size make the
  // boxes scale with the image however wide it renders.
  const w = natural?.w || width || 1;
  const h = natural?.h || height || 1;

  return (
    <div className="relative overflow-hidden rounded-lg border bg-muted">
      {src ? (
        // Plain <img>: the source is an object URL fetched with the access token.
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={src}
          alt="Receipt image with the source of each extracted value outlined"
          className="block h-auto w-full"
          onLoad={(e) => setNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })}
        />
      ) : (
        <div
          role="img"
          aria-label="Loading the receipt image"
          className="w-full animate-pulse bg-muted motion-reduce:animate-none"
          style={{ aspectRatio: `${width || 3} / ${height || 4}` }}
        />
      )}
      {highlights.map((hl) => {
        const [x0, y0, x1, y1] = hl.bbox;
        const active = activeKey === hl.key;
        return (
          <button
            key={hl.key}
            type="button"
            aria-label={`${hl.label}, ${Math.round(hl.confidence * 100)}% confidence`}
            title={`${hl.label} (${Math.round(hl.confidence * 100)}%)`}
            className={cn(
              "absolute cursor-pointer rounded-sm border-2 transition-shadow duration-(--duration-base)",
              BOX[confidenceBand(hl.confidence)],
              active && "z-10 ring-4 ring-primary/60",
            )}
            style={{
              left: `${(x0 / w) * 100}%`,
              top: `${(y0 / h) * 100}%`,
              width: `${((x1 - x0) / w) * 100}%`,
              height: `${((y1 - y0) / h) * 100}%`,
            }}
            onMouseEnter={() => onHover(hl.key)}
            onMouseLeave={() => onHover(null)}
            onFocus={() => onHover(hl.key)}
            onBlur={() => onHover(null)}
            onClick={() => onSelect(hl.key)}
          />
        );
      })}
    </div>
  );
}
