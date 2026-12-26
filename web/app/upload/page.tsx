"use client";
import { ImageUp, Images, Upload } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/app-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { EmptyState, ErrorAlert, Skeleton, Spinner } from "@/components/ui/feedback";
import { Input } from "@/components/ui/input";
import { api, apiUrl } from "@/lib/api";
import type { Sample } from "@/lib/types";

export default function UploadPage() {
  const router = useRouter();
  const [file, setFile] = useState<File | null>(null);
  const [poNumber, setPoNumber] = useState("");
  const [samples, setSamples] = useState<Sample[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null); // "upload" or the sample id in flight
  const [error, setError] = useState<string | null>(null);

  function loadSamples() {
    api
      .samples()
      .then(setSamples)
      .catch((e: Error) => setError(e.message));
  }

  useEffect(loadSamples, []);

  // Both paths return the full DocumentDetail; only its id is needed to navigate.
  async function run(key: string, action: () => Promise<{ id: number }>) {
    setBusy(key);
    setError(null);
    try {
      const doc = await action();
      router.push(`/documents/${doc.id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(null);
    }
  }

  const po = poNumber.trim() || undefined;

  return (
    <>
      <PageHeader
        title="Add invoices"
        description="Each invoice is read, checked against its purchase order and goods receipt, then approved automatically or sent to review."
      />

      <div className="space-y-6">
        <ErrorAlert
          error={error}
          onRetry={
            samples === null
              ? () => {
                  setError(null);
                  loadSamples();
                }
              : undefined
          }
        />

        <Card>
          <CardHeader
            title="Upload a receipt"
            description="PDF (up to 10 pages), PNG or JPEG, up to 15 MB. Reading takes a few seconds with the offline extractor and up to a minute with Claude."
          />
          <CardBody>
            <form
              className="grid gap-4 md:grid-cols-[1fr_16rem_auto] md:items-end"
              onSubmit={(e) => {
                e.preventDefault();
                if (file) void run("upload", () => api.upload(file, po));
              }}
            >
              <label className="block">
                <span className="mb-1.5 block text-sm font-medium">Receipt image</span>
                <input
                  type="file"
                  accept="application/pdf,image/png,image/jpeg"
                  onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                  className="block w-full rounded-md border border-input bg-card text-sm text-muted-foreground shadow-sm file:mr-3 file:h-10 file:border-0 file:border-r file:border-input file:bg-muted file:px-4 file:text-sm file:font-medium file:text-foreground hover:file:bg-border"
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block text-sm font-medium">
                  PO number <span className="font-normal text-muted-foreground">(optional)</span>
                </span>
                <Input placeholder="e.g. PO-2026-1034" value={poNumber} onChange={(e) => setPoNumber(e.target.value)} />
              </label>
              <Button type="submit" variant="primary" disabled={!file || busy !== null}>
                {busy === "upload" ? <Spinner /> : <Upload />}
                {busy === "upload" ? "Reading invoice…" : "Upload and process"}
              </Button>
            </form>
            <p className="mt-3 text-xs text-muted-foreground">
              Without a PO number the system finds the best-matching purchase order by line items. The PO number is also
              used for the samples below.
            </p>
          </CardBody>
        </Card>

        <Card>
          <CardHeader
            title="Or try a real sample receipt"
            description="100 photographed receipts from the public CORD dataset, with human-checked text. Purchase orders were generated from them, some with deliberate problems."
          />
          <CardBody>
            {samples === null ? (
              error ? null : (
                <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
                  {Array.from({ length: 10 }, (_, i) => (
                    <Skeleton key={i} className="aspect-[3/4] w-full" />
                  ))}
                </div>
              )
            ) : samples.length === 0 ? (
              <EmptyState icon={Images} title="No sample receipts found">
                Run <code className="font-mono">python scripts/fetch_data.py</code> on the server to download them.
              </EmptyState>
            ) : (
              <ul className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
                {samples.map((s) => (
                  <li key={s.sample_id} className="flex flex-col overflow-hidden rounded-lg border bg-card">
                    <div className="relative aspect-[3/4] overflow-hidden bg-muted">
                      {/* Plain <img>: next/image would need the API host allow-listed. */}
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={apiUrl(s.image_url)}
                        alt={`Receipt ${s.sample_id}`}
                        loading="lazy"
                        className="size-full object-cover object-top"
                      />
                      {s.ingested && (
                        <Badge tone="primary" className="absolute top-2 left-2 bg-card/90">
                          Added
                        </Badge>
                      )}
                    </div>
                    <div className="flex flex-1 flex-col gap-2 p-3">
                      <code className="truncate font-mono text-xs text-muted-foreground">{s.sample_id}</code>
                      <Button
                        size="sm"
                        variant={s.ingested ? "secondary" : "primary"}
                        className="w-full"
                        disabled={busy !== null}
                        onClick={() => void run(s.sample_id, () => api.ingestSample(s.sample_id, po))}
                        aria-label={`${s.ingested ? "Process again" : "Process"} ${s.sample_id}`}
                      >
                        {busy === s.sample_id ? <Spinner /> : <ImageUp />}
                        {busy === s.sample_id ? "Reading…" : s.ingested ? "Process again" : "Process"}
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>
      </div>
    </>
  );
}
