"""The invoice pipeline: the one file to read to understand what happens to a document.

    ingest()  : store image -> OCR -> LLM extract -> validate -> duplicate check
                -> 3-way match -> route
    correct_field() / correct_line() : reviewer edits, logged, then re-validate+re-match
    approve() / reject()

Routing order matters and is deliberate:
  1. duplicate        – never pay twice; hold regardless of anything else
  2. needs_review     – a low-confidence field may be *why* the match failed, so fix data first
  3. exception        – data is trusted but disagrees with the PO/receipt (a business
                        problem), or it is a credit note, which a human books against
                        the supplier's balance
  4. pending_approval – clean and matched, but above the auto-approve limit: a finance
                        manager signs it off
  5. approved         – straight-through processing (STP), no human touched it

Who may do what (approve(), DECISIONS.md D21): any known user corrects, approves
within their limit and rejects; only a manager approves an exception or a possible
duplicate, and not one whose own edits are in the invoice.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings, User
from .extraction.llm import ExtractionError, LLMClient
from .extraction.schema import DOCUMENT_TYPES, HEADER_FIELDS, TEXT_FIELDS, Extraction
from .extraction.validate import (
    CheckedField,
    CheckedLine,
    Thresholds,
    canonical_text,
    check,
    finalize,
    reconcile,
)
from .matching import InvoiceLine, find_po, similarity, three_way_match
from .models import Correction, Document, Event, ExtractedField, LineItem, PurchaseOrder, utcnow
from .money import fmt, parse_amount, parse_quantity
from .ocr import OcrDocument, OcrService, sha256_bytes

FINAL = {"approved", "exported", "rejected"}
BILLED = ("approved", "exported")  # statuses whose quantities count as already invoiced
# Text fields whose correction can change whether the document is a duplicate.
IDENTITY_FIELDS = {"document_type", "supplier_name", "invoice_number", "currency"}


@dataclass
class Services:
    settings: Settings
    llm: LLMClient
    ocr: OcrService


def log(doc: Document, kind: str, detail: str) -> None:
    doc.events.append(Event(kind=kind, detail=detail, at=utcnow()))  # set now: unflushed rows have no DB default yet


def touch(doc: Document) -> None:
    """Mark the document row itself as changed, so its version goes up even when
    only child rows (fields, line items) were edited. Every human action calls it."""
    doc.updated_at = utcnow()


def field_value(doc: Document, name: str) -> str | None:
    return next((f.value for f in doc.fields if f.name == name), None)


def document_type(doc: Document) -> str:
    return field_value(doc, "document_type") or "invoice"


def amount_in_base(doc: Document, settings: Settings) -> float | None:
    """The invoice total in the base currency, for approval limits. None (no total,
    or no exchange rate) is treated as above every limit."""
    total = parse_amount(field_value(doc, "total"))
    if total is None:
        return None
    return settings.to_base(total, doc.currency)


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
    ext = ".png" if "png" in media_type else ".jpg"  # PDFs arrive here already rendered to PNG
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
    doc.currency = svc.settings.base_currency  # until the document or its PO says otherwise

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

    fields, lines, grounded = check(extraction, ocr, svc.settings.thresholds, svc.settings.base_currency)
    if all(f.value is None for f in fields) and not lines:
        for f in fields:
            if f.name in HEADER_FIELDS:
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


_LEGAL_FORMS = {"pt", "cv", "tbk", "pte", "ltd", "inc", "llc", "co", "corp", "gmbh", "bv", "sdn", "bhd"}


def invoice_key(number: str | None) -> str:
    """'INV-0912', 'inv 0912' and 'INV/0912' are the same printed number."""
    return re.sub(r"[^A-Z0-9]", "", (number or "").upper())


def same_supplier(a: str | None, b: str | None) -> bool | None:
    """True/False when both names are known, None when either is missing.
    Legal forms ("PT", "Pte Ltd") are ignored; spelling variants still match."""
    if not a or not b:
        return None
    strip = lambda s: " ".join(w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in _LEGAL_FORMS)  # noqa: E731
    return similarity(strip(a), strip(b)) >= 0.5


def _check_duplicate(session: Session, doc: Document) -> None:
    """Possible duplicates, strongest evidence first:
    1. the identical file;
    2. the same invoice number from the same supplier (a different supplier may
       well use the same number: that is logged, not held);
    3. the same total and line amounts, of the same document type and currency,
       from a supplier that is not known to be different. This catches a bill
       re-sent under a new number. A credit note is never the twin of an invoice."""
    doc.duplicate_of = doc.duplicate_reason = None
    others = session.scalars(
        select(Document).where(Document.id != doc.id, Document.status != "rejected").order_by(Document.id)
    ).all()
    me_type, me_sup = document_type(doc), field_value(doc, "supplier_name")
    me_num_raw = field_value(doc, "invoice_number")
    me_num, me_cur = invoice_key(me_num_raw), field_value(doc, "currency")

    same_file = next((o for o in others if o.sha256 == doc.sha256), None)
    if same_file:
        doc.duplicate_of, doc.duplicate_reason = same_file.id, "identical file already received"
    if not doc.duplicate_of and me_num:
        for o in others:
            if invoice_key(field_value(o, "invoice_number")) != me_num or document_type(o) != me_type:
                continue
            if same_supplier(me_sup, field_value(o, "supplier_name")) is False:
                log(doc, "note", f"#{o.id} has the same invoice number from a different supplier: not a duplicate")
                continue
            doc.duplicate_of = o.id
            doc.duplicate_reason = f"invoice number {me_num_raw} was already received from this supplier"
            break
    if not doc.duplicate_of:
        fp = fingerprint(doc)
        for o in others if fp else []:
            if fingerprint(o) != fp or document_type(o) != me_type:
                continue
            o_cur = field_value(o, "currency")
            if me_cur and o_cur and me_cur != o_cur:
                continue
            if same_supplier(me_sup, field_value(o, "supplier_name")) is False:
                continue
            o_num_raw = field_value(o, "invoice_number")
            doc.duplicate_of = o.id
            doc.duplicate_reason = "same total and line amounts as an earlier invoice" + (
                f" (that one is {o_num_raw}, this one {me_num_raw})"
                if o_num_raw and me_num_raw and invoice_key(o_num_raw) != me_num
                else ""
            )
            break
    if doc.duplicate_of:
        log(doc, "duplicate", f"possible duplicate of #{doc.duplicate_of}: {doc.duplicate_reason}")


# ---------------------------------------------------------------------------
# match + route
# ---------------------------------------------------------------------------
def _po_dict(po: PurchaseOrder) -> dict:
    return {
        "po_number": po.po_number,
        "vendor": po.vendor,
        "currency": po.currency,
        "lines": po.lines,
        "gr_number": po.gr_number,
        "gr_lines": po.gr_lines,
    }


def invoiced_before(session: Session, doc: Document, po_number: str) -> dict[int, float]:
    """Quantity per PO line already billed by other approved or exported invoices."""
    out: dict[int, float] = {}
    others = session.scalars(
        select(Document).where(Document.id != doc.id, Document.po_number == po_number, Document.status.in_(BILLED))
    ).all()
    for o in others:
        if document_type(o) == "credit_note":
            continue
        for row in (o.match or {}).get("lines", []):
            if row.get("po_line") is not None:
                out[row["po_line"]] = out.get(row["po_line"], 0.0) + (row.get("invoice_qty") or 1)
    return out


def rematch(session: Session, svc: Services, doc: Document) -> None:
    lines = [InvoiceLine(li.description, li.quantity, li.unit_price, li.amount) for li in doc.line_items]
    po_field = next((f for f in doc.fields if f.name == "po_number"), None)
    if po_field is None:
        po_field = ExtractedField(name="po_number", value=None, confidence=1.0, reasons=[], source=None)
        doc.fields.append(po_field)
    printed_cur = field_value(doc, "currency")

    if document_type(doc) == "credit_note":
        # A credit note reduces what we owe; it is not checked against a PO or a receipt.
        po_field.value, po_field.confidence, po_field.needs_review = None, 1.0, False
        po_field.reasons = ["credit notes are not matched to a purchase order"]
        doc.po_number = None
        doc.currency = printed_cur or svc.settings.base_currency
        supplier = field_value(doc, "supplier_name") or "the supplier"
        doc.match = {
            "status": "credit_note",
            "po_number": None,
            "gr_number": None,
            "vendor": None,
            "currency": doc.currency,
            "lines": [],
            "issues": [
                f"credit note from {supplier}: check which invoice it reduces, then approve it as a supplier credit"
            ],
        }
        doc.vendor = field_value(doc, "supplier_name")
        route(doc, svc.settings)
        return

    po = None
    printed = field_value(doc, "po_reference")
    if doc.po_supplied and doc.po_number:
        row = session.get(PurchaseOrder, doc.po_number)
        po = _po_dict(row) if row else None
        po_field.value, po_field.confidence = doc.po_number, 1.0
        po_field.reasons = [] if row else [f"{doc.po_number} does not exist"]
    elif printed and session.get(PurchaseOrder, printed.strip()):
        po = _po_dict(session.get(PurchaseOrder, printed.strip()))
        ref = next(f for f in doc.fields if f.name == "po_reference")
        po_field.value, po_field.confidence = po["po_number"], ref.confidence
        po_field.reasons = ["printed on the invoice"]
        doc.po_number = po["po_number"]
    else:
        all_pos = [_po_dict(p) for p in session.scalars(select(PurchaseOrder)).all()]
        po, score = find_po(lines, all_pos)
        missing = [f"printed PO {printed} does not exist"] if printed else []
        if po:
            po_field.value, po_field.confidence = po["po_number"], score
            po_field.reasons = [*missing, f"auto-matched by line items (score {score:.2f})"]
            doc.po_number = po["po_number"]
        else:
            po_field.value, po_field.confidence = None, 1.0
            po_field.reasons = [*missing, "no open PO resembles this invoice"]
            doc.po_number = None
    # A weak auto-match is itself a field a human should confirm, and so is an
    # auto-match when the invoice names a PO we do not have.
    po_field.needs_review = (
        po_field.value is not None
        and not doc.po_supplied
        and (po_field.confidence < 0.8 or (bool(printed) and printed.strip() != po_field.value))
    )

    doc.currency = printed_cur or (po or {}).get("currency") or svc.settings.base_currency
    before = invoiced_before(session, doc, po["po_number"]) if po else {}
    doc.match = three_way_match(lines, po, svc.settings.price_tolerance, printed_cur, before)
    doc.vendor = doc.match.get("vendor")
    route(doc, svc.settings)


def route(doc: Document, settings: Settings | None = None) -> None:
    if doc.status in FINAL:
        return
    before = doc.status
    # Any earlier approval no longer applies once the document is routed again.
    doc.approved_by = doc.override_reason = None
    needs = [f for f in doc.fields if f.needs_review] + [l for l in doc.line_items if l.needs_review]
    limit = settings.auto_approve_limit if settings else None
    amount = amount_in_base(doc, settings) if settings else None
    if doc.duplicate_of:
        doc.status = "duplicate"
    elif needs:
        doc.status = "needs_review"
    elif doc.match.get("status") in ("mismatch", "no_po", "credit_note"):
        doc.status = "exception"
    elif limit is not None and (amount is None or amount > limit):
        doc.status = "pending_approval"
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


def user_for(svc: Services, reviewer: str) -> User:
    user = svc.settings.users.get(reviewer)
    if user is None:
        raise ActionError(f"unknown user {reviewer!r}", 403)
    return user


def check_version(doc: Document, expected: int | None) -> None:
    """Refuse an action based on a stale screen: someone else saved in between."""
    if expected is not None and expected != doc.version:
        raise ActionError(
            f"invoice #{doc.id} was changed by someone else since you opened it "
            f"(version {doc.version}, yours {expected}); reload it and check again",
            409,
        )


def correct_field(
    session: Session,
    svc: Services,
    doc: Document,
    name: str,
    value: str | None,
    reviewer: str,
    expected_version: int | None = None,
) -> None:
    user_for(svc, reviewer)
    check_version(doc, expected_version)
    _editable(doc)
    touch(doc)
    if name in TEXT_FIELDS:
        _correct_text(session, svc, doc, name, value, reviewer)
        return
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
    if new is not None and document_type(doc) == "credit_note":
        new = fmt(abs(float(new)))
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


def _correct_text(session: Session, svc: Services, doc: Document, name: str, value: str | None, reviewer: str) -> None:
    f = next((f for f in doc.fields if f.name == name), None)
    if f is None:  # a document ingested before this field existed
        f = ExtractedField(name=name, value=None, confidence=1.0, reasons=[], source=None)
        doc.fields.append(f)
    new = canonical_text(name, value)
    if name == "currency" and new is not None and not re.fullmatch(r"[A-Z]{3}", new):
        raise ActionError(f"{value!r} is not a three-letter currency code")
    if name == "document_type" and new is not None and new not in DOCUMENT_TYPES:
        raise ActionError(f"document type must be one of {', '.join(DOCUMENT_TYPES)}")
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
    if name in IDENTITY_FIELDS:
        _check_duplicate(session, doc)
    _after_edit(session, svc, doc)


def correct_line(
    session: Session,
    svc: Services,
    doc: Document,
    idx: int,
    changes: dict,
    reviewer: str,
    expected_version: int | None = None,
) -> None:
    user_for(svc, reviewer)
    check_version(doc, expected_version)
    _editable(doc)
    touch(doc)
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
        if key in ("unit_price", "amount") and new is not None and document_type(doc) == "credit_note":
            new = abs(new)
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


def revalidate(doc: Document, threshold: float | Thresholds, currency: str | None = None) -> None:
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
    reconcile(fields, lines, currency or doc.currency)
    finalize(fields.values(), lines, threshold)
    for f in doc.fields:
        if f.name in fields and not f.corrected:
            c = fields[f.name]
            f.confidence, f.reasons, f.needs_review = round(c.confidence, 3), c.reasons, c.needs_review
    for row, c in zip(doc.line_items, lines, strict=False):
        if not row.corrected:
            row.confidence, row.reasons, row.needs_review = round(c.confidence, 3), c.reasons, c.needs_review


def _after_edit(session: Session, svc: Services, doc: Document) -> None:
    revalidate(doc, svc.settings.thresholds, field_value(doc, "currency") or doc.currency)
    if doc.status == "approved":
        doc.status = "needs_review"  # an edit re-opens an approved (not yet exported) invoice
    rematch(session, svc, doc)


def _money(amount: float, currency: str) -> str:
    return f"{currency} {amount:,.2f}".rstrip("0").rstrip(".")


def approve(
    session: Session,
    svc: Services,
    doc: Document,
    reviewer: str,
    override_reason: str | None,
    expected_version: int | None = None,
) -> None:
    user = user_for(svc, reviewer)
    check_version(doc, expected_version)
    if doc.status in ("exported", "rejected"):
        raise ActionError(f"document is {doc.status}", 409)
    if doc.status == "approved":
        return
    reason = (override_reason or "").strip()
    override = doc.match.get("status") in ("mismatch", "no_po") or bool(doc.duplicate_of)
    if doc.match.get("status") in ("mismatch", "no_po") and not reason:
        raise ActionError("3-way match failed: approving needs an override_reason", 409)
    if doc.duplicate_of and not reason:
        raise ActionError(f"possible duplicate of #{doc.duplicate_of}: approving needs an override_reason", 409)
    if override and user.role != "manager":
        raise ActionError("only a finance manager can approve an exception or a possible duplicate", 403)
    if override:
        own_edits = session.scalars(
            select(Correction.id).where(Correction.document_id == doc.id, Correction.reviewer == reviewer).limit(1)
        ).first()
        if own_edits is not None:
            raise ActionError(
                "you corrected this invoice, so another manager must approve its exception (segregation of duties)",
                403,
            )
    amount = amount_in_base(doc, svc.settings)
    if user.approval_limit is not None and (amount is None or amount > user.approval_limit):
        base = svc.settings.base_currency
        shown = "an unknown amount" if amount is None else _money(amount, base)
        raise ActionError(
            f"{shown} is above your approval limit of {_money(user.approval_limit, base)}: a finance manager must"
            " approve it",
            403,
        )
    # A human approving vouches for every field, so nothing stays "needs review".
    for f in doc.fields:
        f.needs_review = False
    for l in doc.line_items:
        l.needs_review = False
    doc.status, doc.approved_by, doc.override_reason = "approved", reviewer, reason or None
    touch(doc)
    log(doc, "approved", f"{reviewer}" + (f" (override: {reason})" if reason else ""))


def reject(svc: Services, doc: Document, reviewer: str, reason: str, expected_version: int | None = None) -> None:
    user_for(svc, reviewer)
    check_version(doc, expected_version)
    if doc.status == "exported":
        raise ActionError("document already exported", 409)
    doc.status, doc.approved_by, doc.override_reason = "rejected", None, None
    touch(doc)
    log(doc, "rejected", f"{reviewer}: {reason}")
