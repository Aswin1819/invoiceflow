// Tiny fetch wrapper. Every call throws an Error whose message is the API's
// `detail` text on non-2xx, so pages can just show `err.message`.
import type { DocumentDetail, DocumentSummary, ErpBill, ExportBatch, LineItemPatch, Sample, Me, Stats } from "./types";
import { clearSession, getAccessToken } from "./oidc";

export const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8101").replace(/\/$/, "");

// Every call carries the signed-in user's access token (lib/oidc.ts); the API reads
// who is acting from it. Writes also carry the document version the screen was
// showing, so the API can refuse a save based on a stale screen (409).

/** Fired when the API says the sign-in is missing or expired; the session provider listens. */
export const SIGNED_OUT_EVENT = "invoiceflow:signed-out";

function withAuth(init: RequestInit = {}): RequestInit {
  const token = getAccessToken();
  if (!token) return init;
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);
  return { ...init, headers };
}

/** Error that also carries the HTTP status (e.g. to special-case 409). */
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

/** Turn a relative URL from the API (e.g. "/api/documents/1/image") into an absolute one. */
export function apiUrl(path: string): string {
  return /^https?:\/\//.test(path) ? path : `${API_BASE}${path.startsWith("/") ? "" : "/"}${path}`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(apiUrl(path), withAuth(init));
  } catch {
    // fetch only rejects on network failure (server down, CORS, DNS).
    throw new ApiError(`Cannot reach the API at ${API_BASE}. Is the backend running?`, 0);
  }
  if (res.status === 401) {
    clearSession();
    window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      // FastAPI validation errors put an array in `detail`; stringify those.
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* body was not JSON; keep the status text */
    }
    throw new ApiError(detail, res.status);
  }
  return res.json() as Promise<T>;
}

function json<T>(method: string, path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export const api = {
  stats: () => request<Stats>("/api/stats"),
  me: () => request<Me>("/api/me"),
  samples: () => request<Sample[]>("/api/samples"),
  documents: (status?: string) =>
    request<DocumentSummary[]>(`/api/documents${status ? `?status=${encodeURIComponent(status)}` : ""}`),
  reviewQueue: () => request<DocumentSummary[]>("/api/review-queue"),
  document: (id: number | string) => request<DocumentDetail>(`/api/documents/${id}`),

  upload: (file: File, poNumber?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (poNumber) form.append("po_number", poNumber);
    // No Content-Type header: the browser sets the multipart boundary itself.
    return request<DocumentDetail>("/api/documents", { method: "POST", body: form });
  },
  ingestSample: (sampleId: string, poNumber?: string) =>
    json<DocumentDetail>("POST", "/api/documents/from-sample", {
      sample_id: sampleId,
      po_number: poNumber || null,
    }),

  patchField: (id: number, version: number, name: string, value: string | null) =>
    json<DocumentDetail>("PATCH", `/api/documents/${id}/fields/${encodeURIComponent(name)}`, {
      value,
      expected_version: version,
    }),
  patchLineItem: (id: number, version: number, idx: number, patch: LineItemPatch) =>
    json<DocumentDetail>("PATCH", `/api/documents/${id}/line-items/${idx}`, {
      ...patch,
      expected_version: version,
    }),
  approve: (id: number, version: number, overrideReason: string | null = null) =>
    json<DocumentDetail>("POST", `/api/documents/${id}/approve`, {
      override_reason: overrideReason,
      expected_version: version,
    }),
  reject: (id: number, version: number, reason: string) =>
    json<DocumentDetail>("POST", `/api/documents/${id}/reject`, {
      reason,
      expected_version: version,
    }),

  createExport: () => json<ExportBatch>("POST", "/api/exports", {}),
  exports: () => request<ExportBatch[]>("/api/exports"),
  erpBills: () => request<ErpBill[]>("/mock-erp/bills"),
};

/** Fetch an image the API only serves to signed-in users, as an object URL for <img>. */
export async function fetchImage(path: string): Promise<string> {
  const res = await fetch(apiUrl(path), withAuth());
  if (!res.ok) throw new ApiError(`image: ${res.status}`, res.status);
  return URL.createObjectURL(await res.blob());
}
