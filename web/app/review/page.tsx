"use client";
import { ArrowRight, CircleCheck } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/app-header";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { Chips, ConfidenceBar } from "@/components/ui/confidence";
import { EmptyState, ErrorAlert, TableSkeleton } from "@/components/ui/feedback";
import { Table, Td, Th, Tr } from "@/components/ui/input";
import { api } from "@/lib/api";
import { formatMoney } from "@/lib/format";
import type { DocumentSummary } from "@/lib/types";

/** Short, plain reasons a document is in the queue, derived from the summary fields. */
function reasons(d: DocumentSummary): string[] {
  const out: string[] = [];
  if (d.duplicate_of !== null) out.push(`may duplicate #${d.duplicate_of}`);
  if (d.status === "exception") out.push("does not match the PO");
  if (d.match_status === "no_po") out.push("no purchase order found");
  if (d.review_count > 0) out.push(`${d.review_count} value${d.review_count === 1 ? "" : "s"} to check`);
  return out;
}

export default function ReviewPage() {
  const router = useRouter();
  const [docs, setDocs] = useState<DocumentSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  function load() {
    api
      .reviewQueue()
      .then(setDocs)
      .catch((e: Error) => setError(e.message));
  }

  useEffect(load, []);

  return (
    <>
      <PageHeader
        title="Review queue"
        description="Invoices the system would not approve on its own, least certain first. Open one to fix values or decide."
      />
      <div className="space-y-6">
        <ErrorAlert
          error={error}
          onRetry={() => {
            setError(null);
            load();
          }}
        />
        <Card>
          <CardBody>
            {docs === null ? (
              error ? null : (
                <TableSkeleton />
              )
            ) : docs.length === 0 ? (
              <EmptyState
                icon={CircleCheck}
                title="Nothing to review"
                action={
                  <Button asChild variant="secondary">
                    <Link href="/">Back to the dashboard</Link>
                  </Button>
                }
              >
                Every invoice so far was confident and matched its purchase order.
              </EmptyState>
            ) : (
              <Table>
                <thead>
                  <tr>
                    <Th>Lowest confidence</Th>
                    <Th>Invoice</Th>
                    <Th>Status</Th>
                    <Th>Vendor</Th>
                    <Th className="text-right">Total</Th>
                    <Th>Why it is here</Th>
                    <Th>
                      <span className="sr-only">Open</span>
                    </Th>
                  </tr>
                </thead>
                <tbody>
                  {docs.map((d) => (
                    <Tr key={d.id} interactive onClick={() => router.push(`/documents/${d.id}`)}>
                      <Td>
                        <ConfidenceBar value={d.min_confidence} />
                      </Td>
                      <Td>
                        <span className="font-medium">#{d.id}</span>
                        <div className="max-w-40 truncate text-xs text-muted-foreground">{d.filename}</div>
                      </Td>
                      <Td>
                        <StatusBadge value={d.status} />
                      </Td>
                      <Td className="max-w-48 truncate">{d.vendor ?? d.supplier_name ?? "—"}</Td>
                      <Td className="text-right tabular-nums">{formatMoney(d.total, d.currency)}</Td>
                      <Td>
                        <Chips items={reasons(d)} />
                      </Td>
                      <Td className="text-right">
                        <Button asChild size="sm" variant="secondary">
                          <Link href={`/documents/${d.id}`} aria-label={`Review invoice ${d.id}`}>
                            Review <ArrowRight />
                          </Link>
                        </Button>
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
