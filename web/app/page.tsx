"use client";
import { ArrowRight, FileStack, Inbox, PencilLine, Send, Zap } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { PageHeader } from "@/components/app-header";
import { StatusBadge, statusLabel } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { ConfidenceBar } from "@/components/ui/confidence";
import { Alert, EmptyState, ErrorAlert, Spinner, TableSkeleton } from "@/components/ui/feedback";
import { Select, Table, Td, Th, Tr } from "@/components/ui/input";
import { api } from "@/lib/api";
import { formatDate, formatMoney, formatPct } from "@/lib/format";
import { STATUSES, type DocumentSummary, type ExportBatch, type Stats } from "@/lib/types";

export default function Dashboard() {
  const router = useRouter();
  const [stats, setStats] = useState<Stats | null>(null);
  const [docs, setDocs] = useState<DocumentSummary[] | null>(null);
  const [status, setStatus] = useState(""); // "" = all statuses
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [lastExport, setLastExport] = useState<ExportBatch | null>(null);

  const load = useCallback(async () => {
    try {
      setError(null);
      const [s, d] = await Promise.all([api.stats(), api.documents(status || undefined)]);
      setStats(s);
      setDocs(d);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [status]);

  useEffect(() => {
    // Fetch on mount and whenever the status filter changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  async function exportApproved() {
    setExporting(true);
    try {
      setError(null);
      setLastExport(await api.createExport());
      await load(); // exported documents change status, so refresh the table
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setExporting(false);
    }
  }

  const approvedCount = stats?.by_status.approved ?? 0;
  // After a failed load the tiles show a dash instead of pulsing forever.
  const blank = error ? "—" : undefined;

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Every invoice, where it stands, and how many went through without anyone touching them."
        action={
          <Button
            variant="primary"
            onClick={exportApproved}
            disabled={exporting || approvedCount === 0}
            title={approvedCount === 0 ? "Nothing is approved yet" : undefined}
          >
            {exporting ? <Spinner /> : <Send />}
            {exporting ? "Sending…" : `Send ${approvedCount || ""} approved to accounting`.replace("  ", " ")}
          </Button>
        }
      />

      <div className="space-y-6">
        <ErrorAlert error={error} onRetry={load} />
        {lastExport && (
          <Alert tone="success" title={`Export batch #${lastExport.id} sent`}>
            {lastExport.count === 0 ? (
              "There were no approved invoices to send."
            ) : (
              <>
                {lastExport.count} invoice{lastExport.count === 1 ? "" : "s"} booked as{" "}
                <span className="font-mono">{lastExport.erp_bill_ids.join(", ")}</span>.{" "}
                <Link href="/exports" className="font-medium text-primary underline-offset-4 hover:underline">
                  View exports
                </Link>
              </>
            )}
          </Alert>
        )}

        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <StatTile icon={FileStack} label="Invoices" value={stats?.total ?? blank} hint="All documents received" />
          <StatTile
            icon={Inbox}
            label="Waiting for review"
            value={stats?.review_queue ?? blank}
            hint="Low confidence, match problems or duplicates"
            href="/review"
          />
          <StatTile
            icon={Zap}
            label="Auto-approved"
            value={stats ? formatPct(stats.straight_through_rate) : blank}
            hint="Approved with no human touch"
          />
          <StatTile
            icon={PencilLine}
            label="Corrections"
            value={stats?.corrections ?? blank}
            hint="Values fixed by reviewers"
          />
        </div>

        <Card>
          <CardHeader
            title="Documents"
            description="Click a row to see the receipt, the extracted values and the match."
            action={
              <label className="flex items-center gap-2 text-sm text-muted-foreground">
                Show
                <Select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Filter by status">
                  <option value="">All statuses</option>
                  {STATUSES.map((s) => (
                    <option key={s} value={s}>
                      {statusLabel(s)}
                      {stats?.by_status[s] !== undefined ? ` (${stats.by_status[s]})` : ""}
                    </option>
                  ))}
                </Select>
              </label>
            }
          />
          <CardBody>
            {docs === null ? (
              error ? null : (
                <TableSkeleton />
              )
            ) : docs.length === 0 ? (
              <EmptyState
                icon={FileStack}
                title={status ? `No documents with status "${statusLabel(status)}"` : "No invoices yet"}
                action={
                  !status && (
                    <Button asChild variant="primary">
                      <Link href="/upload">
                        Add your first invoice <ArrowRight />
                      </Link>
                    </Button>
                  )
                }
              >
                {status
                  ? "Try another filter."
                  : "Upload a receipt image or pick one of the 100 real sample receipts to see the pipeline run."}
              </EmptyState>
            ) : (
              <Table>
                <thead>
                  <tr>
                    <Th>Invoice</Th>
                    <Th>Status</Th>
                    <Th>Vendor</Th>
                    <Th>PO</Th>
                    <Th className="text-right">Total</Th>
                    <Th>3-way match</Th>
                    <Th>Lowest confidence</Th>
                    <Th className="hidden xl:table-cell">Received</Th>
                  </tr>
                </thead>
                <tbody>
                  {docs.map((d) => (
                    <Tr
                      key={d.id}
                      className="cursor-pointer hover:bg-muted/60"
                      onClick={() => router.push(`/documents/${d.id}`)}
                    >
                      <Td>
                        <Link
                          href={`/documents/${d.id}`}
                          onClick={(e) => e.stopPropagation()}
                          className="font-medium text-primary underline-offset-4 hover:underline"
                        >
                          #{d.id}
                        </Link>
                        <div className="max-w-40 truncate text-xs text-muted-foreground">{d.filename}</div>
                      </Td>
                      <Td>
                        <StatusBadge value={d.status} />
                      </Td>
                      <Td className="max-w-48 truncate">
                        {d.vendor ?? <span className="text-muted-foreground">—</span>}
                      </Td>
                      <Td className="font-mono text-xs whitespace-nowrap">{d.po_number ?? "—"}</Td>
                      <Td className="text-right tabular-nums">{formatMoney(d.total, d.currency)}</Td>
                      <Td>
                        <StatusBadge value={d.match_status} />
                      </Td>
                      <Td>
                        <ConfidenceBar value={d.min_confidence} />
                      </Td>
                      <Td className="hidden text-xs whitespace-nowrap text-muted-foreground xl:table-cell">
                        {formatDate(d.created_at)}
                      </Td>
                    </Tr>
                  ))}
                </tbody>
              </Table>
            )}
          </CardBody>
        </Card>
      </div>
    </>
  );
}

type StatTileProps = {
  icon: typeof FileStack;
  label: string;
  value: string | number | undefined;
  hint: string;
  href?: string;
};

function StatTile({ icon: Icon, label, value, hint, href }: StatTileProps) {
  const body = (
    <Card className={href ? "h-full transition-colors hover:border-primary/50" : "h-full"}>
      <CardBody className="p-4 sm:p-5">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Icon className="size-4 text-primary" aria-hidden />
          {label}
        </div>
        <div className="mt-2 text-3xl font-semibold tracking-tight tabular-nums">
          {value ?? <span className="inline-block h-8 w-12 animate-pulse rounded bg-muted align-middle" />}
        </div>
        <p className="mt-1 text-xs text-muted-foreground">{hint}</p>
      </CardBody>
    </Card>
  );
  return href ? (
    <Link href={href} className="rounded-xl">
      {body}
    </Link>
  ) : (
    body
  );
}
