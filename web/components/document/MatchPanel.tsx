// 3-way match result: invoice vs purchase order vs goods receipt.
import { StatusBadge } from "@/components/ui/badge";
import { Alert } from "@/components/ui/feedback";
import { Table, Td, Th, Tr } from "@/components/ui/input";
import { formatMoney } from "@/lib/format";
import type { Match } from "@/lib/types";

export default function MatchPanel({ match, currency }: { match: Match; currency: string }) {
  const n = (v: number | null) => (v === null ? "—" : v);
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-xs text-muted-foreground">Result</dt>
          <dd className="mt-1">
            <StatusBadge value={match.status} />
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Purchase order</dt>
          <dd className="mt-1 font-mono text-xs">{match.po_number ?? "—"}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Goods receipt</dt>
          <dd className="mt-1 font-mono text-xs">{match.gr_number ?? "—"}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Vendor</dt>
          <dd className="mt-1 font-medium">{match.vendor ?? "—"}</dd>
        </div>
      </dl>

      {match.lines.length > 0 && (
        <Table>
          <thead>
            <tr>
              <Th>Item</Th>
              <Th className="text-right">Invoiced</Th>
              <Th className="text-right">Ordered</Th>
              <Th className="text-right">Received</Th>
              <Th className="text-right">Invoice price</Th>
              <Th className="text-right">PO price</Th>
              <Th>Check</Th>
            </tr>
          </thead>
          <tbody>
            {match.lines.map((l, i) => (
              <Tr key={i}>
                <Td className="min-w-32">{l.description}</Td>
                <Td className="text-right tabular-nums">{n(l.invoice_qty)}</Td>
                <Td className="text-right tabular-nums">{n(l.po_qty)}</Td>
                <Td className="text-right tabular-nums">{n(l.received_qty)}</Td>
                <Td className="text-right tabular-nums">{formatMoney(l.invoice_price, currency)}</Td>
                <Td className="text-right tabular-nums">{formatMoney(l.po_price, currency)}</Td>
                <Td>
                  <StatusBadge value={l.status} />
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}

      {match.issues.length > 0 ? (
        <Alert tone={match.status === "matched" ? "warning" : "danger"} title="Problems found">
          <ul className="list-disc space-y-0.5 pl-4">
            {match.issues.map((issue, i) => (
              <li key={i}>{issue}</li>
            ))}
          </ul>
        </Alert>
      ) : (
        match.status === "matched" && (
          <p className="text-sm text-muted-foreground">Quantities and prices agree with the PO and goods receipt.</p>
        )
      )}
    </div>
  );
}
