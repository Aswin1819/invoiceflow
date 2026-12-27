// Shapes copied verbatim from docs/API.md. Keep these in sync with the backend.

export type Status =
  "needs_review" | "exception" | "duplicate" | "pending_approval" | "approved" | "exported" | "rejected";

export const STATUSES: Status[] = [
  "needs_review",
  "exception",
  "duplicate",
  "pending_approval",
  "approved",
  "exported",
  "rejected",
];

export type Role = "clerk" | "ap_manager" | "admin";
/** The signed-in user, as the API read them from the access token (GET /api/me). */
export type Me = {
  id: string;
  name: string;
  role: Role;
  approval_limit: number | null;
  base_currency: string;
  auto_approve_limit: number;
};

export type Health = {
  ok: boolean;
  llm: "fake" | "anthropic" | "claude_code" | "replay";
  model: string;
  db: "sqlite" | "postgresql";
};

export type Stats = {
  total: number;
  by_status: Record<string, number>;
  review_queue: number; // needs_review + exception + duplicate + pending_approval
  straight_through_rate: number; // auto-approved / processed, 0..1
  corrections: number;
};

export type Sample = { sample_id: string; image_url: string; ingested: boolean };

export type Source = {
  page: number; // 1-based (receipts are single-page)
  bbox: [number, number, number, number] | null; // x0,y0,x1,y1 in image pixels
  text: string; // the OCR text that was cited
};

export type Field = {
  // Amounts (subtotal, tax, service_charge, discount, total) and text fields
  // (document_type, supplier_name, invoice_number, invoice_date, currency, po_reference, po_number).
  name: string;
  label: string;
  kind: "amount" | "text";
  value: string | null; // normalised (numbers as plain digits, e.g. "45500")
  confidence: number; // 0..1
  needs_review: boolean;
  reasons: string[];
  source: Source | null;
  corrected: boolean;
  original_value: string | null; // what the model said, if corrected
};

export type LineItem = {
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

export type MatchLine = {
  po_line?: number | null;
  billed_before?: number;
  description: string;
  invoice_qty: number | null;
  po_qty: number | null;
  received_qty: number | null;
  invoice_price: number | null;
  po_price: number | null;
  status: "ok" | "price_mismatch" | "qty_over_received" | "not_on_po";
};

export type Match = {
  status: "matched" | "mismatch" | "no_po" | "credit_note" | "pending";
  po_number: string | null;
  currency?: string | null;
  gr_number: string | null;
  vendor: string | null;
  lines: MatchLine[];
  issues: string[];
};

export type DocumentSummary = {
  id: number;
  filename: string;
  status: string;
  vendor: string | null;
  po_number: string | null;
  total: number | null;
  currency: string;
  document_type: "invoice" | "credit_note" | "receipt" | "other";
  supplier_name: string | null;
  invoice_number: string | null;
  version: number; // send back as expected_version on every write
  approved_by: string | null;
  match_status: string;
  min_confidence: number | null;
  review_count: number;
  duplicate_of: number | null;
  created_at: string;
};

export type DocEvent = { at: string; kind: string; detail: string };

export type LlmUsage = {
  model: string;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  latency_ms: number;
  billing?: "api" | "subscription";
};

export type DocumentDetail = DocumentSummary & {
  image_url: string;
  width: number;
  height: number;
  fields: Field[];
  line_items: LineItem[];
  match: Match;
  duplicate: { is_duplicate: boolean; duplicate_of: number | null; reason: string | null };
  events: DocEvent[];
  llm: LlmUsage;
};

export type ExportBatch = {
  id: number;
  created_at: string;
  count: number;
  documents: number[];
  erp_bill_ids: string[];
};

export type Correction = {
  id: number;
  document_id: number;
  field: string;
  old_value: string | null;
  new_value: string | null;
  reviewer: string;
  at: string;
};

export type PurchaseOrder = {
  po_number: string;
  vendor: string;
  currency: string;
  total: number;
  lines: { description: string; quantity: number; unit_price: number }[];
  gr_number: string | null;
};

// The contract does not specify the bill shape, so treat it as opaque JSON.
export type ErpBill = Record<string, unknown>;

// Body of PATCH /line-items/{idx}: every edit field is optional.
export type LineItemPatch = {
  description?: string;
  quantity?: number | null;
  unit_price?: number | null;
  amount?: number | null;
};
