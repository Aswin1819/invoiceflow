# InvoiceFlow+ HTTP API (contract)

Base URL: `http://localhost:8101`. All JSON. CORS allows `http://localhost:3101`.
Money values are numbers in the document currency (CORD receipts are Indonesian Rupiah, `IDR`, no decimals).

## Document lifecycle

```
upload ─► OCR ─► extract (LLM) ─► validate ─► duplicate check ─► 3-way match ─► route
                                                                                 │
          ┌──────────────────────────────────────────────────────────────────────┤
          ▼                       ▼                      ▼                       ▼
     needs_review            exception               duplicate               approved (auto, "STP")
   (low-confidence        (PO / goods-receipt     (same image or same           │
    field or line)          mismatch)               vendor+total+items)         ▼
          │  reviewer corrects / approves / rejects                          exported
          └──────────────────────────────► approved ─► exported   (or rejected)
```

`status` ∈ `needs_review | exception | duplicate | approved | exported | rejected`

## Endpoints

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/health` | – | `{"ok": true, "llm": "fake"|"anthropic", "db": "sqlite"|"postgresql"}` |
| GET | `/api/stats` | – | `Stats` |
| GET | `/api/samples` | – | `Sample[]` real CORD receipts available to ingest |
| POST | `/api/documents/from-sample` | `{"sample_id": "cord-test-007", "po_number": null}` | `DocumentDetail` |
| POST | `/api/documents` | multipart: `file` (png/jpg), optional `po_number` | `DocumentDetail` |
| GET | `/api/documents?status=needs_review` | – | `DocumentSummary[]` (newest first; `status` optional) |
| GET | `/api/review-queue` | – | `DocumentSummary[]` with status `needs_review`, `exception` or `duplicate`, lowest confidence first |
| GET | `/api/documents/{id}` | – | `DocumentDetail` |
| GET | `/api/documents/{id}/image` | – | the image bytes |
| PATCH | `/api/documents/{id}/fields/{name}` | `{"value": "123000", "reviewer": "ap-clerk"}` | `DocumentDetail` (re-validated + re-matched) |
| PATCH | `/api/documents/{id}/line-items/{idx}` | `{"description"?, "quantity"?, "unit_price"?, "amount"?, "reviewer"}` | `DocumentDetail` |
| POST | `/api/documents/{id}/approve` | `{"reviewer": "ap-clerk", "override_reason": null}` | `DocumentDetail`; 409 if match exception and no `override_reason` |
| POST | `/api/documents/{id}/reject` | `{"reviewer": "ap-clerk", "reason": "..."}` | `DocumentDetail` |
| POST | `/api/exports` | `{}` | `ExportBatch` – pushes every `approved` doc to the mock accounting system |
| GET | `/api/exports` | – | `ExportBatch[]` |
| GET | `/api/corrections` | – | `Correction[]` |
| GET | `/api/purchase-orders` | – | `PurchaseOrder[]` |
| GET | `/mock-erp/bills` | – | bills the mock accounting system has received |

Errors: `{"detail": "message"}` with 4xx.

## Shapes

```ts
type Stats = {
  total: number;
  by_status: Record<string, number>;
  review_queue: number;          // needs_review + exception + duplicate
  straight_through_rate: number; // auto-approved / processed, 0..1
  corrections: number;
};

type Sample = { sample_id: string; image_url: string; ingested: boolean };

type Source = {            // citation back to the document
  page: number;            // 1-based (receipts are single-page)
  bbox: [number, number, number, number] | null; // x0,y0,x1,y1 in image pixels
  text: string;            // the OCR text that was cited
};

type Field = {
  name: "subtotal" | "tax" | "service_charge" | "discount" | "total" | "po_number";
  label: string;
  value: string | null;    // normalised (numbers as plain digits, e.g. "45500")
  confidence: number;      // 0..1, calibrated (see backend/app/extraction/validate.py)
  needs_review: boolean;
  reasons: string[];       // why confidence was lowered, human-readable
  source: Source | null;
  corrected: boolean;
  original_value: string | null; // what the model said, if corrected
};

type LineItem = {
  idx: number;
  description: string;
  quantity: number | null;
  unit_price: number | null;
  amount: number | null;
  confidence: number;
  needs_review: boolean;
  reasons: string[];
  source: Source | null;
  corrected: boolean;
};

type MatchLine = {
  description: string;
  invoice_qty: number | null; po_qty: number | null; received_qty: number | null;
  invoice_price: number | null; po_price: number | null;
  status: "ok" | "price_mismatch" | "qty_over_received" | "not_on_po";
};

type Match = {
  status: "matched" | "mismatch" | "no_po" | "pending";
  po_number: string | null;
  gr_number: string | null;
  vendor: string | null;
  lines: MatchLine[];
  issues: string[];
};

type DocumentSummary = {
  id: number; filename: string; status: string;
  vendor: string | null; po_number: string | null; total: number | null; currency: string;
  match_status: string; min_confidence: number | null; review_count: number;
  duplicate_of: number | null; created_at: string;
};

type DocumentDetail = DocumentSummary & {
  image_url: string; width: number; height: number;
  fields: Field[]; line_items: LineItem[]; match: Match;
  duplicate: { is_duplicate: boolean; duplicate_of: number | null; reason: string | null };
  events: { at: string; kind: string; detail: string }[];
  llm: { model: string; input_tokens: number; output_tokens: number; cost_usd: number; latency_ms: number };
};

type ExportBatch = { id: number; created_at: string; count: number; documents: number[]; erp_bill_ids: string[] };
type Correction = { id: number; document_id: number; field: string; old_value: string | null; new_value: string | null; reviewer: string; at: string };
type PurchaseOrder = { po_number: string; vendor: string; total: number; lines: { description: string; quantity: number; unit_price: number }[]; gr_number: string | null };
```
