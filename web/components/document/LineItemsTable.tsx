"use client";
// Line items with inline editing of description, quantity, unit price and amount.
import { Check, Pencil, X } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Chips, ConfidenceBar } from "@/components/ui/confidence";
import { Alert } from "@/components/ui/feedback";
import { Input, Table, Td, Th, Tr } from "@/components/ui/input";
import { formatMoney } from "@/lib/format";
import type { LineItem, LineItemPatch } from "@/lib/types";
import { cn } from "@/lib/utils";

type Props = {
  items: LineItem[];
  currency: string;
  activeKey: string | null;
  onHover: (key: string | null) => void;
  onSave: (idx: number, patch: LineItemPatch) => Promise<void>;
  readOnly: boolean;
};

// Inputs hold strings; this is the editor's working copy of one row.
type Draft = { description: string; quantity: string; unit_price: string; amount: string };

const LABELS: Record<keyof Draft, string> = {
  description: "Description",
  quantity: "Quantity",
  unit_price: "Unit price",
  amount: "Amount",
};

const toStr = (n: number | null) => (n === null ? "" : String(n));
// Money: strip thousands separators so "45.500" and "45,500" both mean 45500 (IDR has no
// decimals). Quantities keep their decimal point.
const toNum = (s: string, money: boolean): number | null => {
  const t = money ? s.trim().replace(/[.,\s]/g, "") : s.trim().replace(",", ".");
  return t === "" ? null : Number(t);
};

export default function LineItemsTable({ items, currency, activeKey, onHover, onSave, readOnly }: Props) {
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState<Draft>({ description: "", quantity: "", unit_price: "", amount: "" });
  const [saving, setSaving] = useState(false);
  const [inputError, setInputError] = useState<string | null>(null);

  function startEdit(li: LineItem) {
    setEditing(li.idx);
    setInputError(null);
    setDraft({
      description: li.description,
      quantity: toStr(li.quantity),
      unit_price: toStr(li.unit_price),
      amount: toStr(li.amount),
    });
  }

  async function save(li: LineItem) {
    // Send only what changed, so the correction log stays meaningful.
    const patch: LineItemPatch = {};
    if (draft.description !== li.description) patch.description = draft.description;
    for (const k of ["quantity", "unit_price", "amount"] as const) {
      const n = toNum(draft[k], k !== "quantity");
      if (n !== null && !Number.isFinite(n)) {
        setInputError(`${LABELS[k]} must be a number.`);
        return;
      }
      if (n !== li[k]) patch[k] = n;
    }
    if (Object.keys(patch).length === 0) {
      setEditing(null);
      return;
    }
    setSaving(true);
    try {
      await onSave(li.idx, patch);
      setEditing(null);
    } catch {
      // The page shows the error; keep the editor open.
    } finally {
      setSaving(false);
    }
  }

  if (items.length === 0) {
    return (
      <Alert tone="warning" title="No line items were read">
        Without line items the invoice cannot be checked against the purchase order. Review the receipt by hand.
      </Alert>
    );
  }

  const input = (k: keyof Draft, cls: string) => (
    <Input
      aria-label={LABELS[k]}
      value={draft[k]}
      onChange={(e) => setDraft({ ...draft, [k]: e.target.value })}
      className={cn("h-8", cls)}
    />
  );

  return (
    <div className="space-y-3">
      {inputError && <Alert tone="danger">{inputError}</Alert>}
      <Table>
        <thead>
          <tr>
            <Th>#</Th>
            <Th>Description</Th>
            <Th className="text-right">Qty</Th>
            <Th className="text-right">Unit price</Th>
            <Th className="text-right">Amount</Th>
            <Th>Confidence</Th>
            <Th>
              <span className="sr-only">Actions</span>
            </Th>
          </tr>
        </thead>
        <tbody>
          {items.map((li) => {
            const key = `line:${li.idx}`;
            const isEditing = !readOnly && editing === li.idx;
            return (
              <Tr
                key={li.idx}
                id={key}
                className={cn(
                  activeKey === key && "bg-primary-soft",
                  li.needs_review && activeKey !== key && "bg-warning-soft/50",
                )}
                onMouseEnter={() => onHover(key)}
                onMouseLeave={() => onHover(null)}
              >
                <Td className="text-muted-foreground tabular-nums">{li.idx + 1}</Td>
                <Td className="min-w-40">
                  {isEditing ? input("description", "w-48") : <span className="font-medium">{li.description}</span>}
                  {li.corrected && (
                    <Badge tone="info" className="ml-2">
                      corrected
                    </Badge>
                  )}
                  {li.reasons.length > 0 && (
                    <div className="mt-1">
                      <Chips items={li.reasons} />
                    </div>
                  )}
                </Td>
                <Td className="text-right tabular-nums">
                  {isEditing ? input("quantity", "w-16 text-right") : (li.quantity ?? "—")}
                </Td>
                <Td className="text-right tabular-nums">
                  {isEditing ? input("unit_price", "w-28 text-right") : formatMoney(li.unit_price, currency)}
                </Td>
                <Td className="text-right tabular-nums">
                  {isEditing ? input("amount", "w-28 text-right") : formatMoney(li.amount, currency)}
                </Td>
                <Td>
                  <ConfidenceBar value={li.confidence} />
                </Td>
                <Td className="text-right whitespace-nowrap">
                  {readOnly ? null : isEditing ? (
                    <span className="inline-flex gap-1">
                      <Button size="sm" variant="primary" disabled={saving} onClick={() => void save(li)}>
                        <Check /> Save
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setEditing(null)} aria-label="Cancel edit">
                        <X />
                      </Button>
                    </span>
                  ) : (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => startEdit(li)}
                      aria-label={`Edit line ${li.idx + 1}`}
                    >
                      <Pencil /> Edit
                    </Button>
                  )}
                </Td>
              </Tr>
            );
          })}
        </tbody>
      </Table>
    </div>
  );
}
