"use client";
// The core review screen: receipt with citation boxes on the left; extracted data,
// 3-way match, decision and history on the right.
import { ArrowLeft, Check, FileQuestion, X } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import FieldsTable from "@/components/document/FieldsTable";
import LineItemsTable from "@/components/document/LineItemsTable";
import MatchPanel from "@/components/document/MatchPanel";
import ReceiptViewer, { type Highlight } from "@/components/document/ReceiptViewer";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Alert, EmptyState, ErrorAlert, Skeleton, Spinner } from "@/components/ui/feedback";
import { Input } from "@/components/ui/input";
import { ApiError, api } from "@/lib/api";
import { formatDate, formatMoney } from "@/lib/format";
import type { DocumentDetail, LineItemPatch } from "@/lib/types";
import { useSession } from "@/lib/session";
import { useAuthedImage } from "@/lib/use-authed-image";

// Once a document leaves the review states, edits and decisions are locked.
const FINAL_STATUSES = ["approved", "exported", "rejected"];

export default function DocumentPage() {
  // useParams instead of the `params` prop: it is synchronous in client components.
  const { id } = useParams<{ id: string }>();
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [busy, setBusy] = useState<"approve" | "reject" | "edit" | null>(null);
  // One text box serves as the override reason (approve) or the rejection reason.
  const [reason, setReason] = useState("");
  // Hover wins over the click selection, so moving the mouse previews other boxes.
  const [hovered, setHovered] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const activeKey = hovered ?? selected;
  const { me } = useSession();
  const imageSrc = useAuthedImage(doc ? doc.image_url : null);

  const load = useCallback(() => {
    api
      .document(id)
      .then(setDoc)
      .catch((e: Error) => {
        setError(e.message);
        setNotFound(e instanceof ApiError && e.status === 404);
      });
  }, [id]);

  useEffect(load, [load]);

  // Every mutating endpoint returns the fresh DocumentDetail, so it is swapped in.
  const mutate = useCallback(
    async (kind: "approve" | "reject" | "edit", action: () => Promise<DocumentDetail>) => {
      setBusy(kind);
      setError(null);
      try {
        setDoc(await action());
      } catch (e) {
        setError((e as Error).message);
        // Someone else saved first: show their version so nobody decides on stale data.
        if (e instanceof ApiError && e.status === 409) {
          api.document(id).then(setDoc, () => {});
        }
        throw e; // inline editors stay open on failure
      } finally {
        setBusy(null);
      }
    },
    [id],
  );

  if (!doc && notFound) {
    return (
      <EmptyState
        icon={FileQuestion}
        title={`Invoice #${id} does not exist`}
        action={
          <Button asChild variant="secondary">
            <Link href="/">Back to the dashboard</Link>
          </Button>
        }
      >
        It may have been removed, or the link has a typo.
      </EmptyState>
    );
  }

  if (!doc) {
    return error ? (
      <div className="space-y-4">
        <BackLink />
        <ErrorAlert
          error={error}
          onRetry={() => {
            setError(null);
            load();
          }}
        />
      </div>
    ) : (
      <div className="space-y-6" role="status" aria-label="Loading document">
        <Skeleton className="h-9 w-72" />
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
          <Skeleton className="aspect-[3/4] w-full" />
          <div className="space-y-6">
            <Skeleton className="h-64 w-full" />
            <Skeleton className="h-48 w-full" />
          </div>
        </div>
      </div>
    );
  }

  const readOnly = FINAL_STATUSES.includes(doc.status);

  const highlights: Highlight[] = [
    ...doc.fields.flatMap((f) =>
      f.source?.bbox ? [{ key: `field:${f.name}`, label: f.label, bbox: f.source.bbox, confidence: f.confidence }] : [],
    ),
    ...doc.line_items.flatMap((li) =>
      li.source?.bbox
        ? [{ key: `line:${li.idx}`, label: li.description, bbox: li.source.bbox, confidence: li.confidence }]
        : [],
    ),
  ];

  function selectFromImage(key: string) {
    setSelected(key);
    // Bring the matching table row into view (rows carry the same key as their id).
    document.getElementById(key)?.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  // The API refuses (409) to approve a failed match or a possible duplicate without a
  // reason, so the UI asks for one up front in those cases.
  const needsOverride = doc.duplicate.is_duplicate || doc.match.status === "mismatch" || doc.match.status === "no_po";
  const reviewCount =
    doc.fields.filter((f) => f.needs_review).length + doc.line_items.filter((l) => l.needs_review).length;

  async function approve() {
    if (needsOverride && !reason.trim()) {
      setError(
        "Add a reason before approving an invoice that fails the match or may be a duplicate. It is kept in the audit trail.",
      );
      return;
    }
    await mutate("approve", () => api.approve(doc!.id, doc!.version, reason.trim() || null)).catch(() => {});
    setReason("");
  }

  async function reject() {
    if (!reason.trim()) {
      setError("Add a reason before rejecting, so the vendor and the audit trail know why.");
      return;
    }
    await mutate("reject", () => api.reject(doc!.id, doc!.version, reason.trim())).catch(() => {});
    setReason("");
  }

  const total = doc.fields.find((f) => f.name === "total");
  const totalValue = total?.value ? Number(total.value) : doc.total;

  return (
    <div className="space-y-6">
      <div>
        <BackLink />
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Invoice #{doc.id}</h1>
          <StatusBadge value={doc.status} />
        </div>
        <p className="mt-1 text-sm text-muted-foreground">
          {doc.vendor ?? doc.supplier_name ?? "Unknown vendor"}
          {doc.invoice_number ? ` · ${doc.invoice_number}` : ""} · {formatMoney(totalValue, doc.currency)} ·{" "}
          {doc.filename}
        </p>
      </div>

      <ErrorAlert error={error} title="That did not go through" />

      {doc.status === "pending_approval" && (
        <Alert tone="info" title="Waiting for a finance manager">
          The data is clean and matches the purchase order, but the amount is above the limit for automatic approval.{" "}
          {me?.role === "clerk" ? "A finance manager must approve it." : ""}
        </Alert>
      )}

      {doc.match.status === "credit_note" && !readOnly && (
        <Alert tone="info" title="This is a credit note">
          It lowers what we owe the supplier, so it is never paid. Check which invoice it belongs to, then approve it:
          it is exported to the ERP as a vendor credit.
        </Alert>
      )}

      {doc.duplicate.is_duplicate && (
        <Alert tone="warning" title="This may be a duplicate">
          {doc.duplicate.duplicate_of !== null && (
            <>
              It looks like{" "}
              <Link
                href={`/documents/${doc.duplicate.duplicate_of}`}
                className="font-medium underline underline-offset-4"
              >
                invoice #{doc.duplicate.duplicate_of}
              </Link>
              {doc.duplicate.reason ? ` (${doc.duplicate.reason}). ` : ". "}
            </>
          )}
          {!readOnly && "Approving it anyway needs a reason."}
        </Alert>
      )}

      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <Card className="lg:sticky lg:top-24">
          <CardBody className="space-y-3 p-4">
            <ReceiptViewer
              src={imageSrc}
              width={doc.width}
              height={doc.height}
              highlights={highlights}
              activeKey={activeKey}
              onHover={setHovered}
              onSelect={selectFromImage}
            />
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
              <span>Each box shows where a value was read:</span>
              <Legend cls="border-success bg-success/10" label="90% or more" />
              <Legend cls="border-warning bg-warning/15" label="70–90%" />
              <Legend cls="border-danger bg-danger/15" label="under 70%" />
            </div>
          </CardBody>
        </Card>

        <div className="space-y-6">
          {!readOnly && (
            <Card className="border-primary/30">
              <CardHeader
                title="Decision"
                description={
                  reviewCount > 0
                    ? `${reviewCount} value${reviewCount === 1 ? " is" : "s are"} highlighted for checking. Fix anything wrong below, then decide.`
                    : "Everything was read with high confidence. Check the match, then decide."
                }
              />
              <CardBody className="flex flex-col gap-3 sm:flex-row sm:items-end">
                <label className="block flex-1">
                  <span className="mb-1.5 block text-sm font-medium">
                    Reason{" "}
                    <span className="font-normal text-muted-foreground">
                      {needsOverride ? "(required to approve or reject)" : "(required to reject)"}
                    </span>
                  </span>
                  <Input
                    placeholder={needsOverride ? "e.g. Price change agreed with vendor by email" : "e.g. Not our order"}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </label>
                <div className="flex gap-2">
                  <Button variant="primary" onClick={approve} disabled={busy !== null}>
                    {busy === "approve" ? <Spinner /> : <Check />} Approve
                  </Button>
                  <Button variant="danger" onClick={reject} disabled={busy !== null}>
                    {busy === "reject" ? <Spinner /> : <X />} Reject
                  </Button>
                </div>
              </CardBody>
            </Card>
          )}

          {readOnly && (
            <Alert tone={doc.status === "rejected" ? "info" : "success"} title={`This invoice is ${doc.status}`}>
              It is locked. The timeline below shows who decided and why.
            </Alert>
          )}

          <Card>
            <CardHeader
              title="Header fields"
              description="Hover a row to see where it was read. Empty a value if it is not printed on the document."
            />
            <CardBody>
              <FieldsTable
                fields={doc.fields}
                activeKey={activeKey}
                onHover={setHovered}
                readOnly={readOnly}
                onSave={(name, value) => mutate("edit", () => api.patchField(doc.id, doc.version, name, value))}
              />
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="Line items" />
            <CardBody>
              <LineItemsTable
                items={doc.line_items}
                currency={doc.currency}
                activeKey={activeKey}
                onHover={setHovered}
                readOnly={readOnly}
                onSave={(idx: number, patch: LineItemPatch) =>
                  mutate("edit", () => api.patchLineItem(doc.id, doc.version, idx, patch))
                }
              />
            </CardBody>
          </Card>

          <Card>
            <CardHeader
              title="3-way match"
              description="The invoice compared with the purchase order (what was ordered) and the goods receipt (what arrived)."
            />
            <CardBody>
              <MatchPanel match={doc.match} currency={doc.currency} />
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="Timeline" description="Every step and every human change, oldest first." />
            <CardBody>
              {doc.events.length === 0 ? (
                <p className="text-sm text-muted-foreground">No events yet.</p>
              ) : (
                <ol className="relative space-y-4 border-l pl-5">
                  {doc.events.map((ev, i) => (
                    <li key={i} className="relative">
                      <span className="absolute top-1.5 -left-[1.6rem] size-2.5 rounded-full border-2 border-card bg-primary" />
                      <div className="flex flex-wrap items-baseline gap-x-2">
                        <span className="text-sm font-medium">{ev.kind.replace(/_/g, " ")}</span>
                        <span className="text-xs text-muted-foreground">{formatDate(ev.at)}</span>
                      </div>
                      <p className="mt-0.5 text-sm break-words text-muted-foreground">{ev.detail}</p>
                    </li>
                  ))}
                </ol>
              )}
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="Extraction details" />
            <CardBody>
              <dl className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
                <Detail label="Model">
                  <span className="font-mono text-xs break-all">{doc.llm.model}</span>
                </Detail>
                <Detail label="Tokens in / out">
                  {doc.llm.input_tokens.toLocaleString()} / {doc.llm.output_tokens.toLocaleString()}
                </Detail>
                <Detail label="Cost">
                  {/* Costs per receipt are fractions of a cent, so show 4 decimals. */}
                  {doc.llm.billing === "subscription" ? "Claude subscription" : `$${doc.llm.cost_usd.toFixed(4)}`}
                </Detail>
                <Detail label="Time">{(doc.llm.latency_ms / 1000).toFixed(1)} s</Detail>
              </dl>
            </CardBody>
          </Card>
        </div>
      </div>
    </div>
  );
}

function BackLink() {
  return (
    <Link
      href="/"
      className="-mx-2 inline-flex min-h-8 items-center gap-1 rounded-md px-2 text-sm text-muted-foreground transition-colors duration-(--duration-fast) hover:bg-muted hover:text-foreground"
    >
      <ArrowLeft className="size-4" aria-hidden /> Dashboard
    </Link>
  );
}

function Legend({ cls, label }: { cls: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className={`inline-block size-3 rounded-sm border-2 ${cls}`} aria-hidden />
      {label}
    </span>
  );
}

function Detail({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1">{children}</dd>
    </div>
  );
}
