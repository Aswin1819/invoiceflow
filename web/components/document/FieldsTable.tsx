"use client";
// Header fields (supplier, invoice number, currency, amounts …) with inline editing.
import { AlertTriangle, Check, Pencil, X } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Chips, ConfidenceBar } from "@/components/ui/confidence";
import { Input, Table, Td, Th, Tr } from "@/components/ui/input";
import type { Field } from "@/lib/types";
import { cn } from "@/lib/utils";

type Props = {
  fields: Field[];
  activeKey: string | null;
  onHover: (key: string | null) => void;
  onSave: (name: string, value: string | null) => Promise<void>;
  readOnly: boolean;
};

export default function FieldsTable({ fields, activeKey, onHover, onSave, readOnly }: Props) {
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);

  async function save(name: string) {
    setSaving(true);
    try {
      // An empty input means "this field is not on the receipt".
      await onSave(name, draft.trim() === "" ? null : draft.trim());
      setEditing(null);
    } catch {
      // The page shows the error; keep the editor open so the value can be fixed.
    } finally {
      setSaving(false);
    }
  }

  return (
    <Table>
      <thead>
        <tr>
          <Th>Field</Th>
          <Th>Value</Th>
          <Th>Confidence</Th>
          <Th>Checks</Th>
          <Th>
            <span className="sr-only">Actions</span>
          </Th>
        </tr>
      </thead>
      <tbody>
        {fields.map((f) => {
          const key = `field:${f.name}`;
          // A reload can make the document read-only (approved by someone else): close any open editor.
          const isEditing = !readOnly && editing === f.name;
          return (
            <Tr
              key={f.name}
              id={key}
              className={cn(
                activeKey === key && "bg-primary-soft",
                f.needs_review && activeKey !== key && "bg-warning-soft/50",
              )}
              onMouseEnter={() => onHover(key)}
              onMouseLeave={() => onHover(null)}
            >
              <Td className="font-medium whitespace-nowrap">
                <span className="inline-flex items-center gap-1.5">
                  {f.label}
                  {f.needs_review && <AlertTriangle className="size-3.5 text-warning" aria-label="Needs review" />}
                </span>
              </Td>
              <Td>
                {isEditing ? (
                  <Input
                    autoFocus
                    aria-label={`New value for ${f.label}`}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void save(f.name);
                      if (e.key === "Escape") setEditing(null);
                    }}
                    className={cn("h-8", f.kind === "text" ? "w-full max-w-52 min-w-32" : "w-32")}
                    placeholder="empty = not printed"
                  />
                ) : (
                  <span className={cn("text-sm", f.kind === "amount" ? "font-mono whitespace-nowrap" : "break-words")}>
                    {f.value ?? <span className="text-muted-foreground">—</span>}
                  </span>
                )}
                {f.corrected && (
                  <div className="mt-1 flex items-center gap-1.5 text-xs">
                    <Badge tone="info">corrected</Badge>
                    <span className="text-muted-foreground">was {f.original_value ?? "empty"}</span>
                  </div>
                )}
              </Td>
              <Td>
                <ConfidenceBar value={f.confidence} />
              </Td>
              <Td className="min-w-44">
                <Chips items={f.reasons} />
              </Td>
              <Td className="text-right whitespace-nowrap">
                {readOnly ? null : isEditing ? (
                  <span className="inline-flex gap-1">
                    <Button size="sm" variant="primary" disabled={saving} onClick={() => void save(f.name)}>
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
                    aria-label={`Edit ${f.label}`}
                    onClick={() => {
                      setEditing(f.name);
                      setDraft(f.value ?? "");
                    }}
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
  );
}
