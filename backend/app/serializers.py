"""ORM rows -> the JSON shapes documented in docs/API.md."""

from __future__ import annotations

from datetime import UTC, datetime

from .extraction.schema import FIELD_LABELS
from .models import Document


def iso(dt: datetime | None) -> str | None:
    """SQLite drops timezone info on the way back out; every timestamp we write is
    UTC, so a naive one is re-labelled UTC before it reaches the browser."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


FIELD_ORDER = [
    "document_type",
    "supplier_name",
    "invoice_number",
    "invoice_date",
    "currency",
    "po_reference",
    "po_number",
    "subtotal",
    "tax",
    "service_charge",
    "discount",
    "total",
]
TEXT = {"document_type", "supplier_name", "invoice_number", "invoice_date", "currency", "po_reference", "po_number"}


def _value(doc: Document, name: str) -> str | None:
    return next((f.value for f in doc.fields if f.name == name), None)


def _total(doc: Document) -> float | None:
    v = next((f.value for f in doc.fields if f.name == "total"), None)
    return float(v) if v is not None else None


def _confidences(doc: Document) -> list[float]:
    return [f.confidence for f in doc.fields if f.value is not None] + [l.confidence for l in doc.line_items]


def summary(doc: Document) -> dict:
    confs = _confidences(doc)
    return {
        "id": doc.id,
        "filename": doc.filename,
        "status": doc.status,
        "vendor": doc.vendor,
        "po_number": doc.po_number,
        "total": _total(doc),
        "currency": doc.currency,
        "document_type": _value(doc, "document_type") or "invoice",
        "supplier_name": _value(doc, "supplier_name"),
        "invoice_number": _value(doc, "invoice_number"),
        "version": doc.version,
        "approved_by": doc.approved_by,
        "match_status": (doc.match or {}).get("status", "pending"),
        "min_confidence": round(min(confs), 3) if confs else None,
        "review_count": sum(f.needs_review for f in doc.fields) + sum(l.needs_review for l in doc.line_items),
        "duplicate_of": doc.duplicate_of,
        "created_at": iso(doc.created_at),
    }


def detail(doc: Document) -> dict:
    fields = sorted(doc.fields, key=lambda f: FIELD_ORDER.index(f.name) if f.name in FIELD_ORDER else 99)
    return {
        **summary(doc),
        "image_url": f"/api/documents/{doc.id}/image",
        "width": doc.width,
        "height": doc.height,
        "fields": [
            {
                "name": f.name,
                "label": FIELD_LABELS.get(f.name, f.name),
                "kind": "text" if f.name in TEXT else "amount",
                "value": f.value,
                "confidence": f.confidence,
                "needs_review": f.needs_review,
                "reasons": f.reasons or [],
                "source": f.source,
                "corrected": f.corrected,
                "original_value": f.original_value,
            }
            for f in fields
        ],
        "line_items": [
            {
                "idx": l.idx,
                "description": l.description,
                "quantity": l.quantity,
                "unit_price": l.unit_price,
                "amount": l.amount,
                "confidence": l.confidence,
                "needs_review": l.needs_review,
                "reasons": l.reasons or [],
                "source": l.source,
                "corrected": l.corrected,
            }
            for l in doc.line_items
        ],
        "match": doc.match
        or {"status": "pending", "po_number": None, "gr_number": None, "vendor": None, "lines": [], "issues": []},
        "duplicate": {
            "is_duplicate": doc.duplicate_of is not None,
            "duplicate_of": doc.duplicate_of,
            "reason": doc.duplicate_reason,
        },
        "events": [{"at": iso(e.at), "kind": e.kind, "detail": e.detail} for e in doc.events],
        "llm": doc.llm_usage or {},
    }
