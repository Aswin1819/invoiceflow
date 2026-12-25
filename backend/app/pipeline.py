"""The invoice pipeline: the one file to read to understand what happens to a document.

    ingest()  : store image -> OCR -> LLM extract -> validate -> duplicate check
                -> 3-way match -> route
    correct_field() / correct_line() : reviewer edits, logged, then re-validate+re-match
    approve() / reject()

Routing order matters and is deliberate:
  1. duplicate     – never pay twice; hold regardless of anything else
  2. needs_review  – a low-confidence field may be *why* the match failed, so fix data first
  3. exception     – data is trusted but disagrees with the PO/receipt: a business problem
  4. approved      – straight-through processing (STP), no human touched it
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .extraction.llm import ExtractionError, LLMClient
from .extraction.schema import HEADER_FIELDS, Extraction
from .extraction.validate import CheckedField, CheckedLine, Thresholds, check, finalize, reconcile
from .matching import InvoiceLine, find_po, three_way_match
from .models import Correction, Document, Event, ExtractedField, LineItem, PurchaseOrder, utcnow
from .money import fmt, parse_amount, parse_quantity
from .ocr import CordOcrProvider, OcrDocument, sha256_bytes

FINAL = {"approved", "exported", "rejected"}


@dataclass
class Services:
    settings: Settings
    llm: LLMClient
    ocr: CordOcrProvider


def log(doc: Document, kind: str, detail: str) -> None:
    doc.events.append(Event(kind=kind, detail=detail, at=utcnow()))  # set now: unflushed rows have no DB default yet


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------
def ingest(
    session: Session,
    svc: Services,
    image: bytes,
    filename: str,
    media_type: str = "image/png",
    po_number: str | None = None,
) -> Document:
    sha = sha256_bytes(image)
    upload_dir = svc.settings.upload_dir
    upload_dir.mkdir(parents=True, exist_ok=True)
    ext = ".png" if "png" in media_type else ".jpg"
    path = upload_dir / f"{sha[:16]}{ext}"
    if not path.exists():
        path.write_bytes(image)

    width, height = _image_size(image)
    doc = Document(
        filename=filename,
        sha256=sha,
        image_path=str(path),
        width=width,
        height=height,
        status="received",
        created_at=utcnow(),
    )
    doc.po_number = po_number.strip() if po_number else None
    doc.po_supplied = bool(doc.po_number)
    session.add(doc)
    log(doc, "uploaded", f"{filename} ({len(image):,} bytes)")

    ocr = svc.ocr.ocr(image, sha)
    if ocr:
        doc.sample_id = svc.ocr.doc_id_for(sha)
        doc.width, doc.height = ocr.width, ocr.height
        log(doc, "ocr", f"{len(ocr.tokens)} tokens ({ocr.engine})")
    else:
        log(doc, "ocr", "no OCR available for this image; vision-only extraction, no citations")

    _extract(doc, svc, ocr, image, media_type)
    session.flush()  # assigns doc.id, needed by the duplicate check
    _check_duplicate(session, doc)
    rematch(session, svc, doc)
    return doc


def _image_size(image: bytes) -> tuple[int, int]:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(image)) as im:
            return im.size
    except Exception:
        return (0, 0)


def _extract(doc: Document, svc: Services, ocr: OcrDocument | None, image: bytes, media_type: str) -> None:
    try:
        res = svc.llm.extract(ocr, image, media_type)
        extraction = Extraction.model_validate(res.data)
        doc.llm_usage = {
            "model": res.model,
            "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens,
            "cost_usd": round(res.cost_usd, 6),
            "latency_ms": round(res.latency_ms, 1),
            "billing": res.billing,
        }
        cost = (
            f"${res.cost_usd:.4f}"
            if res.billing == "api"
            else f"{res.input_tokens + res.output_tokens:,} tokens on the Claude subscription"
        )
        log(doc, "extracted", f"{res.model}: {len(extraction.line_items)} line items, {cost}")
    except (ExtractionError, ValidationError) as e:
        # Fail safe: an empty extraction routes everything to a human.
        empty = {"value": None, "confidence": 0.0, "source_token_ids": []}
        extraction = Extraction.model_validate({**{k: empty for k in HEADER_FIELDS}, "line_items": []})
        doc.llm_usage = {
            "model": svc.llm.model,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0,
            "latency_ms": 0,
            "billing": "api",
        }
        log(doc, "extraction_failed", str(e)[:500])

    fields, lines, grounded = check(extraction, ocr, svc.settings.thresholds)
    if all(f.value is None for f in fields) and not lines:
        for f in fields:
            f.confidence, f.needs_review = 0.0, True
            f.reasons.append("nothing could be extracted")
    doc.fields = [
        ExtractedField(
            name=f.name,
            value=f.value,
            confidence=round(f.confidence, 3),
            needs_review=f.needs_review,
            reasons=f.reasons,
            source=f.source,
            grounded_confidence=round(grounded["fields"][f.name][0], 3),
            grounded_reasons=grounded["fields"][f.name][1],
        )
        for f in fields
    ]
    doc.line_items = [
        LineItem(
            idx=i,
            description=l.description,
            quantity=l.quantity,
            unit_price=l.unit_price,
            amount=l.amount,
            confidence=round(l.confidence, 3),
            needs_review=l.needs_review,
            reasons=l.reasons,
            source=l.source,
            grounded_confidence=round(grounded["lines"][i][0], 3),
            grounded_reasons=grounded["lines"][i][1],
        )
        for i, l in enumerate(lines)
    ]


# ---------------------------------------------------------------------------
# duplicates
# ---------------------------------------------------------------------------
def fingerprint(doc: Document) -> str | None:
    total = next((f.value for f in doc.fields if f.name == "total"), None)
    if total is None:
        return None
    amounts = sorted(fmt(li.amount) or "" for li in doc.line_items)
    return json.dumps([total, amounts])


def _check_duplicate(session: Session, doc: Document) -> None:
    others = session.scalars(
        select(Document).where(Document.id != doc.id, Document.status != "rejected").order_by(Document.id)
    ).all()
    same_file = next((o for o in others if o.sha256 == doc.sha256), None)
    if same_file:
        doc.duplicate_of, doc.duplicate_reason = same_file.id, "identical file already received"
    else:
        fp = fingerprint(doc)
        twin = next((o for o in others if fp and fingerprint(o) == fp), None)
        if twin:
            doc.duplicate_of, doc.duplicate_reason = twin.id, "same total and line amounts as an earlier invoice"
    if doc.duplicate_of:
        log(doc, "duplicate", f"possible duplicate of #{doc.duplicate_of}: {doc.duplicate_reason}")


# ---------------------------------------------------------------------------
# match + route
# ---------------------------------------------------------------------------
def _po_dict(po: PurchaseOrder) -> dict:
    return {
        "po_number": po.po_number,
        "vendor": po.vendor,
        "lines": po.lines,
        "gr_number": po.gr_number,
        "gr_lines": po.gr_lines,
    }


def rematch(session: Session, svc: Services, doc: Document) -> None:
    lines = [InvoiceLine(li.description, li.quantity, li.unit_price, li.amount) for li in doc.line_items]
    po_field = next((f for f in doc.fields if f.name == "po_number"), None)
    if po_field is None:
        po_field = ExtractedField(name="po_number", value=None, confidence=1.0, reasons=[], source=None)
        doc.fields.append(po_field)

    po = None
    if doc.po_supplied and doc.po_number:
        row = session.get(PurchaseOrder, doc.po_number)
        po = _po_dict(row) if row else None
        po_field.value, po_field.confidence = doc.po_number, 1.0
        po_field.reasons = [] if row else [f"{doc.po_number} does not exist"]
    else:
        all_pos = [_po_dict(p) for p in session.scalars(select(PurchaseOrder)).all()]
        po, score = find_po(lines, all_pos)
        if po:
            po_field.value, po_field.confidence = po["po_number"], score
            po_field.reasons = [f"auto-matched by line items (score {score:.2f})"]
            doc.po_number = po["po_number"]
        else:
            po_field.value, po_field.confidence = None, 1.0
            po_field.reasons = ["no open PO resembles this invoice"]
            doc.po_number = None
    # A weak auto-match is itself a field a human should confirm.
    po_field.needs_review = po_field.value is not None and po_field.confidence < 0.8 and not doc.po_supplied

    doc.match = three_way_match(lines, po, svc.settings.price_tolerance)
    doc.vendor = doc.match.get("vendor")
    route(doc)


def route(doc: Document) -> None:
    if doc.status in FINAL:
        return
    before = doc.status
    # Any earlier approval no longer applies once the document is routed again.
    doc.approved_by = doc.override_reason = None
    needs = [f for f in doc.fields if f.needs_review] + [l for l in doc.line_items if l.needs_review]
    if doc.duplicate_of:
        doc.status = "duplicate"
    elif needs:
        doc.status = "needs_review"
    elif doc.match.get("status") in ("mismatch", "no_po"):
        doc.status = "exception"
    else:
        doc.status, doc.approved_by = "approved", "auto"
    if doc.status != before:
        log(doc, "routed", f"{before or 'new'} -> {doc.status}")


# ---------------------------------------------------------------------------
# human actions
# ---------------------------------------------------------------------------
class ActionError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _editable(doc: Document) -> None:
    if doc.status in ("exported", "rejected"):
        raise ActionError(f"document is {doc.status}", 409)


def correct_field(session: Session, svc: Services, doc: Document, name: str, value: str | None, reviewer: str) -> None:
    _editable(doc)
    if name == "po_number":
        doc.po_number = (value or "").strip() or None
        doc.po_supplied = bool(doc.po_number)
        f = next((f for f in doc.fields if f.name == "po_number"), None)
        old = f.value if f else None
        session.add(
            Correction(
                document_id=doc.id,
                field=name,
                old_value=old,
                new_value=doc.po_number,
                reviewer=reviewer,
                old_confidence=f.confidence if f else None,
            )
        )
        log(doc, "corrected", f"{reviewer}: po_number {old!r} -> {doc.po_number!r}")
        if doc.status == "approved":
            doc.status = "needs_review"
        rematch(session, svc, doc)
        return
    f = next((f for f in doc.fields if f.name == name), None)
    if f is None or name not in HEADER_FIELDS:
        raise ActionError(f"unknown field {name!r}", 404)
    new = fmt(parse_amount(value)) if value not in (None, "") else None
    if value not in (None, "") and new is None:
        raise ActionError(f"{value!r} is not an amount")
    session.add(
        Correction(
            document_id=doc.id,
            field=name,
            old_value=f.value,
            new_value=new,
            old_confidence=f.confidence,
            reviewer=reviewer,
        )
    )
    log(doc, "corrected", f"{reviewer}: {name} {f.value!r} -> {new!r}")
    if not f.corrected:
        f.original_value = f.value
    f.value, f.corrected, f.confidence, f.needs_review = new, True, 1.0, False
    f.reasons = [f"corrected by {reviewer}"]
    _after_edit(session, svc, doc)


def correct_line(session: Session, svc: Services, doc: Document, idx: int, changes: dict, reviewer: str) -> None:
    _editable(doc)
    li = next((l for l in doc.line_items if l.idx == idx), None)
    if li is None:
        raise ActionError(f"no line item {idx}", 404)
    for key in ("description", "quantity", "unit_price", "amount"):
        if key not in changes or changes[key] is None:
            continue
        raw = changes[key]
        new = (
            str(raw).strip()
            if key == "description"
            else (parse_quantity(raw) if key == "quantity" else parse_amount(raw))
        )
        if new is None and str(raw).strip():
            raise ActionError(f"{key} {raw!r} is not a number")
        old = getattr(li, key)
        session.add(
            Correction(
                document_id=doc.id,
                field=f"line_items[{idx}].{key}",
                old_value=None if old is None else str(old),
                new_value=None if new is None else str(new),
                old_confidence=li.confidence,
                reviewer=reviewer,
            )
        )
        setattr(li, key, new)
    li.corrected, li.confidence, li.needs_review, li.reasons = True, 1.0, False, [f"corrected by {reviewer}"]
    log(doc, "corrected", f"{reviewer}: line {idx + 1} {sorted(k for k in changes if changes[k] is not None)}")
    _after_edit(session, svc, doc)


def revalidate(doc: Document, threshold: float | Thresholds) -> None:
    """Re-run the arithmetic checks on the current (partly human-corrected) values.
    Corrected items are locked: they count in the sums but are never re-flagged."""
    fields = {
        f.name: CheckedField(
            name=f.name,
            value=f.value,
            raw=f.value,
            locked=f.corrected,
            confidence=1.0 if f.corrected else f.grounded_confidence,
            reasons=list(f.reasons) if f.corrected else list(f.grounded_reasons or []),
        )
        for f in doc.fields
        if f.name in HEADER_FIELDS
    }
    lines = [
        CheckedLine(
            description=l.description,
            quantity=l.quantity,
            unit_price=l.unit_price,
            amount=l.amount,
            locked=l.corrected,
            confidence=1.0 if l.corrected else l.grounded_confidence,
            reasons=list(l.reasons) if l.corrected else list(l.grounded_reasons or []),
        )
        for l in doc.line_items
    ]
    reconcile(fields, lines)
    finalize(fields.values(), lines, threshold)
    for f in doc.fields:
        if f.name in fields and not f.corrected:
            c = fields[f.name]
            f.confidence, f.reasons, f.needs_review = round(c.confidence, 3), c.reasons, c.needs_review
    for row, c in zip(doc.line_items, lines, strict=False):
        if not row.corrected:
            row.confidence, row.reasons, row.needs_review = round(c.confidence, 3), c.reasons, c.needs_review


def _after_edit(session: Session, svc: Services, doc: Document) -> None:
    revalidate(doc, svc.settings.thresholds)
    if doc.status == "approved":
        doc.status = "needs_review"  # an edit re-opens an approved (not yet exported) invoice
    rematch(session, svc, doc)


def approve(session: Session, svc: Services, doc: Document, reviewer: str, override_reason: str | None) -> None:
    if doc.status in ("exported", "rejected"):
        raise ActionError(f"document is {doc.status}", 409)
    if doc.status == "approved":
        return
    if doc.match.get("status") in ("mismatch", "no_po") and not (override_reason or "").strip():
        raise ActionError("3-way match failed: approving needs an override_reason", 409)
    if doc.duplicate_of and not (override_reason or "").strip():
        raise ActionError(f"possible duplicate of #{doc.duplicate_of}: approving needs an override_reason", 409)
    # A human approving vouches for every field, so nothing stays "needs review".
    for f in doc.fields:
        f.needs_review = False
    for l in doc.line_items:
        l.needs_review = False
    doc.status, doc.approved_by, doc.override_reason = "approved", reviewer, override_reason
    log(doc, "approved", f"{reviewer}" + (f" (override: {override_reason})" if override_reason else ""))


def reject(doc: Document, reviewer: str, reason: str) -> None:
    if doc.status == "exported":
        raise ActionError("document already exported", 409)
    doc.status, doc.approved_by, doc.override_reason = "rejected", None, None
    log(doc, "rejected", f"{reviewer}: {reason}")
