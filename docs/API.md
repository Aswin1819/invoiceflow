# InvoiceFlow+ HTTP API (contract)

Base URL: `http://localhost:8101`. All JSON. CORS allows `http://localhost:3101`.
Money values are numbers in the document currency (CORD receipts are Indonesian Rupiah, `IDR`, no decimals).
Approval limits are in the base currency (`INVOICEFLOW_BASE_CURRENCY`, default IDR).

## Document lifecycle

```
upload ─► OCR ─► extract (LLM) ─► validate ─► duplicate check ─► 3-way match ─► route
                                                                                 │
          ┌──────────────────────────────────────────────────────────────────────┤
          ▼                       ▼                      ▼                       ▼
     needs_review            exception               duplicate               approved (auto, "STP")
   (low-confidence        (PO / goods-receipt     (same file, same supplier      │   or pending_approval
    field or line)          mismatch, or a          + number, or same amounts    ▼   (clean, but above the
                            credit note)            under a new number)              auto-approve limit)
          │  reviewer corrects / approves / rejects                          exported
          └──────────────────────────────► approved ─► exported   (or rejected)
```

`status` ∈ `needs_review | exception | duplicate | pending_approval | approved | exported | rejected`

**Sign-in.** Every endpoint except `/api/health`, `/api/samples` and the sample images needs
`Authorization: Bearer <access token>` from the OIDC provider (Keycloak, the dev IdP, or the
customer's IdP). The API checks the signature against the provider's JWKS, the issuer
(`INVOICEFLOW_OIDC_ISSUER`), the audience (`invoiceflow-api`) and the expiry. A missing or bad
token is 401. The user is the token's `preferred_username`, and their role is the strongest of
the realm roles `clerk` < `ap_manager` < `admin` (none of them: 403). A `reviewer` field in a
body is ignored. See DECISIONS.md D27.

**Who may act.** A clerk approves up to the clerk limit, and never an exception or a possible
duplicate (403). A manager may override with `override_reason`, but not on a document they
corrected (403). Only an admin may call the ERP syncs (`POST /api/purchase-orders`,
`POST /api/suppliers`).

**Concurrent edits.** Every write may send `expected_version` (the `version` it last saw). If
the document changed since, the API answers 409 and the client should reload. Every human action
bumps `version`.

## Endpoints

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/health` | – | `{"ok": true, "llm": "fake"|"anthropic", "db": "sqlite"|"postgresql"}` |
| GET | `/api/stats` | – | `Stats` |
| GET | `/api/samples` | – | `Sample[]` real CORD receipts available to ingest |
| POST | `/api/documents/from-sample` | `{"sample_id": "cord-test-007", "po_number": null}` | `DocumentDetail` |
| POST | `/api/documents` | multipart: `file` (png/jpg/pdf), optional `po_number` | `DocumentDetail`; 413 over 15 MB, 40 megapixels or 10 PDF pages; 415 for anything else |
| GET | `/api/documents?status=needs_review` | – | `DocumentSummary[]` (newest first; `status` optional) |
| GET | `/api/review-queue` | – | `DocumentSummary[]` with status `needs_review`, `exception`, `duplicate` or `pending_approval`, lowest confidence first |
| GET | `/api/documents/{id}` | – | `DocumentDetail` |
| GET | `/api/documents/{id}/image` | – | the image bytes |
| PATCH | `/api/documents/{id}/fields/{name}` | `{"value": "123000", "expected_version"?: 3}` | `DocumentDetail` (re-validated + re-matched; supplier or number edits re-run the duplicate check) |
| PATCH | `/api/documents/{id}/line-items/{idx}` | `{"description"?, "quantity"?, "unit_price"?, "amount"?, "expected_version"?}` | `DocumentDetail` |
| POST | `/api/documents/{id}/approve` | `{"override_reason": null, "expected_version"?}` | `DocumentDetail`; 409 if exception/duplicate and no `override_reason`, or stale version; 403 for role or limit |
| POST | `/api/documents/{id}/reject` | `{"reason": "...", "expected_version"?}` | `DocumentDetail` |
| GET | `/api/me` | – | `Me`: the signed-in user as the API read them from the token |
| POST | `/api/suppliers` | `SupplierIn[]` | `{"created": n, "updated": n, "rechecked": number[]}`: ERP sync of the supplier master (admin); re-matches waiting documents that have a PO |
| GET | `/api/suppliers` | – | `SupplierIn[]` |
| POST | `/api/purchase-orders` | `PurchaseOrderIn[]` | `{"created": n, "updated": n, "rechecked": number[]}`: ERP sync; upserts POs and goods receipts and re-matches documents still waiting on a human whose PO is in the batch or that had no PO |
| POST | `/api/exports` | `{}` | `ExportBatch` – pushes every `approved` doc to the mock accounting system |
| GET | `/api/exports` | – | `ExportBatch[]` |
| GET | `/api/corrections` | – | `Correction[]` |
| GET | `/api/purchase-orders` | – | `PurchaseOrder[]` |
| GET | `/mock-erp/bills` | – | bills and vendor credits the mock accounting system has received (`type`: `bill` or `vendor_credit`) |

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
  name: string;            // text: document_type, supplier_name, invoice_number, invoice_date,
                           //       currency, po_reference; amounts: subtotal, tax, service_charge,
                           //       discount, total
  kind: "text" | "amount";
  label: string;
  value: string | null;    // amounts normalised to plain digits ("45500"); a printed "exempt" tax is "0"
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
  po_line: number | null;  // index of the PO line it matched
  billed_before: number;   // quantity already on approved/exported invoices for that PO line
};

type Match = {
  status: "matched" | "mismatch" | "no_po" | "pending" | "credit_note";
  currency: string | null;
  supplier?: { status: "same" | "alias" | "mismatch"; invoice: string; po: string; code: string | null } | null;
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
  document_type: string | null; supplier_name: string | null; invoice_number: string | null;
  version: number; approved_by: string | null;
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
type PurchaseOrder = { po_number: string; vendor: string; currency: string; total: number; lines: { description: string; quantity: number; unit_price: number }[]; gr_number: string | null };
type PurchaseOrderIn = { po_number: string; vendor: string; currency?: string; lines: { description: string; quantity: number; unit_price: number }[];
                         gr_number?: string | null; gr_lines?: { description: string; received_qty: number }[] };
type Me = { id: string; name: string; role: "clerk" | "ap_manager" | "admin"; approval_limit: number | null;
            base_currency: string; auto_approve_limit: number };
type SupplierIn = { code: string; name: string; aliases: string[] };   // aliases: other names the supplier prints
```
