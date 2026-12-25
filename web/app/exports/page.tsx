"use client";
import { Landmark, Send } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/app-header";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { EmptyState, ErrorAlert, TableSkeleton } from "@/components/ui/feedback";
import { Table, Td, Th, Tr } from "@/components/ui/input";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { ErpBill, ExportBatch } from "@/lib/types";

export default function ExportsPage() {
  const [batches, setBatches] = useState<ExportBatch[] | null>(null);
  const [bills, setBills] = useState<ErpBill[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  function load() {
    // Independent requests, so one failing endpoint does not hide the other.
    api
      .exports()
      .then(setBatches)
      .catch((e: Error) => setError(e.message));
    api
      .erpBills()
      .then(setBills)
      .catch((e: Error) => setError(e.message));
  }

  useEffect(load, []);

  return (
    <>
      <PageHeader
        title="Exports"
        description="Approved invoices sent to the accounting system. Each invoice carries an idempotency key, so sending it twice never books it twice."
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
          <CardHeader title="Export batches" />
          <CardBody>
            {batches === null ? (
              error ? null : (
                <TableSkeleton rows={3} />
              )
            ) : batches.length === 0 ? (
              <EmptyState icon={Send} title="Nothing exported yet">
                Approve invoices, then use “Send approved to accounting” on the dashboard.
              </EmptyState>
            ) : (
              <Table>
                <thead>
                  <tr>
                    <Th>Batch</Th>
                    <Th>Sent</Th>
                    <Th className="text-right">Invoices</Th>
                    <Th>Documents</Th>
                    <Th>Bills created</Th>
                  </tr>
                </thead>
                <tbody>
                  {batches.map((b) => (
                    <Tr key={b.id}>
                      <Td className="font-medium">#{b.id}</Td>
                      <Td className="whitespace-nowrap text-muted-foreground">{formatDate(b.created_at)}</Td>
                      <Td className="text-right tabular-nums">{b.count}</Td>
                      <Td>
                        {b.documents.length === 0
                          ? "—"
                          : b.documents.map((id, i) => (
                              <span key={id}>
                                {i > 0 && ", "}
                                <Link
                                  href={`/documents/${id}`}
                                  className="text-primary underline-offset-4 hover:underline"
                                >
                                  #{id}
                                </Link>
                              </span>
                            ))}
                      </Td>
                      <Td className="font-mono text-xs">{b.erp_bill_ids.join(", ") || "—"}</Td>
                    </Tr>
                  ))}
                </tbody>
              </Table>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader
            title="Bills in the accounting system"
            description="What the mock ERP stored, exactly as it received it."
          />
          <CardBody>
            {bills === null ? (
              error ? null : (
                <TableSkeleton rows={2} />
              )
            ) : bills.length === 0 ? (
              <EmptyState icon={Landmark} title="No bills received yet" />
            ) : (
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                {bills.map((bill, i) => (
                  <pre
                    key={i}
                    className="max-h-80 overflow-auto rounded-lg border bg-muted/50 p-4 font-mono text-xs leading-relaxed"
                  >
                    {JSON.stringify(bill, null, 2)}
                  </pre>
                ))}
              </div>
            )}
          </CardBody>
        </Card>
      </div>
    </>
  );
}
