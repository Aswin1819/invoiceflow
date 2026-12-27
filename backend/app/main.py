"""FastAPI app: thin HTTP layer over app/pipeline.py.

Run:  uvicorn app.main:app --port 8101   (from backend/)

`create_app()` takes optional overrides so tests can inject an in-memory database
and a scripted fake LLM without monkeypatching.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from . import auth, pipeline, serializers
from .config import Settings, User, get_settings
from .db import init_db, make_engine, make_session_factory, session_scope
from .erp import MockErp, export_approved
from .extraction.llm import LLMClient, make_client
from .models import Correction, Document, ExportBatch, PurchaseOrder, Supplier
from .ocr import OcrService
from .seed import seed_purchase_orders
from .serializers import iso


class SampleIn(BaseModel):
    sample_id: str
    po_number: str | None = None


# The acting user comes from the access token (app/auth.py), never from the body.
# Every write may send the document `version` it was shown (`expected_version`):
# a stale one is a 409.
class FieldIn(BaseModel):
    value: str | None
    expected_version: int | None = None


class LineIn(BaseModel):
    description: str | None = None
    quantity: str | float | None = None
    unit_price: str | float | None = None
    amount: str | float | None = None
    expected_version: int | None = None


class ApproveIn(BaseModel):
    override_reason: str | None = None
    expected_version: int | None = None


class RejectIn(BaseModel):
    reason: str = ""
    expected_version: int | None = None


class PoLineIn(BaseModel):
    description: str
    quantity: float = Field(gt=0)
    unit_price: float = Field(ge=0)


class GrLineIn(BaseModel):
    description: str
    received_qty: float = Field(ge=0)


class SupplierIn(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    aliases: list[str] = []


class PurchaseOrderIn(BaseModel):
    po_number: str = Field(min_length=1, max_length=64)
    vendor: str
    currency: str = Field(default="IDR", pattern=r"^[A-Z]{3}$")
    lines: list[PoLineIn] = Field(min_length=1)
    gr_number: str | None = None
    gr_lines: list[GrLineIn] = []


MAX_UPLOAD = 15 * 1024 * 1024
MAX_PIXELS = 40_000_000  # ~ an A4 page at 600 dpi; bigger is a scan setting gone wrong or a decompression bomb
MAX_PDF_PAGES = 10
PDF_DPI = 150


class UploadRejected(ValueError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def sniff_image_type(data: bytes) -> str | None:
    """Media type from the file's own bytes (PIL decodes the header), or None."""
    from PIL import Image

    if data[:5] == b"%PDF-":
        return "application/pdf"
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
            fmt = im.format
    except Image.DecompressionBombError:
        raise UploadRejected(413, "image has too many pixels") from None
    except Exception:
        return None
    return {"PNG": "image/png", "JPEG": "image/jpeg"}.get(fmt or "")


def check_pixels(data: bytes) -> None:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        w, h = im.size
    if w * h > MAX_PIXELS:
        raise UploadRejected(413, f"image is {w}x{h} pixels; the limit is {MAX_PIXELS // 1_000_000} megapixels")


def pdf_to_png(data: bytes) -> tuple[bytes, int]:
    """Render every page and stack them top to bottom into one PNG. OCR, citations
    and the receipt viewer then work unchanged on multi-page invoices."""
    import pypdfium2 as pdfium
    from PIL import Image

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        raise UploadRejected(415, f"PDF could not be opened: {e}") from None
    try:
        n = len(pdf)
        if n == 0:
            raise UploadRejected(415, "PDF has no pages")
        if n > MAX_PDF_PAGES:
            raise UploadRejected(413, f"PDF has {n} pages; the limit is {MAX_PDF_PAGES}")
        pages = [pdf[i].render(scale=PDF_DPI / 72).to_pil().convert("RGB") for i in range(n)]
    finally:
        pdf.close()
    width = max(p.width for p in pages)
    height = sum(p.height for p in pages)
    if width * height > MAX_PIXELS:
        raise UploadRejected(413, "PDF pages are too large to process")
    sheet = Image.new("RGB", (width, height), "white")
    y = 0
    for p in pages:
        sheet.paste(p, (0, y))
        y += p.height
    out = io.BytesIO()
    sheet.save(out, "PNG", optimize=True)
    return out.getvalue(), n


REVIEW_STATUSES = ("needs_review", "exception", "duplicate", "pending_approval")  # a human must act


def create_app(
    settings: Settings | None = None, llm: LLMClient | None = None, key_for: Callable | None = None
) -> FastAPI:
    """`key_for(token, settings)` returns the key that signed a token; by default it is
    fetched from the identity provider's JWKS. Tests pass a local test key."""
    settings = settings or get_settings()
    engine = make_engine(settings.database_url)
    if settings.database_url.startswith("sqlite"):
        Path(settings.database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    init_db(engine)
    factory = make_session_factory(engine)
    svc = pipeline.Services(
        settings=settings, llm=llm or make_client(settings), ocr=OcrService(settings.cord_dir, settings.ocr_engine)
    )
    with factory() as s:
        seed_purchase_orders(s, settings.derived_dir / "purchase_orders.json")
        s.commit()

    app = FastAPI(title="InvoiceFlow+", version="1.0")
    app.add_middleware(
        CORSMiddleware, allow_origins=list(settings.cors_origins), allow_methods=["*"], allow_headers=["*"]
    )
    app.state.svc = svc
    app.state.key_for = key_for or auth.jwks_key
    signed_in, admin = Depends(auth.require("clerk")), Depends(auth.require("admin"))

    def db() -> Iterator[Session]:
        yield from session_scope(factory)

    def get_doc(doc_id: int, s: Session) -> Document:
        doc = s.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, f"document {doc_id} not found")
        return doc

    def act(s: Session, fn: Callable[..., None], *args: object) -> None:
        try:
            fn(*args)
            s.flush()  # the version check happens here, so a lost race is a 409, not a 500
        except pipeline.ActionError as e:
            raise HTTPException(e.status_code, str(e)) from e
        except StaleDataError as e:
            raise HTTPException(409, "someone else saved this invoice at the same moment; reload it") from e

    @app.get("/api/health")
    def health():
        return {"ok": True, "llm": svc.llm.name, "model": svc.llm.model, "db": engine.dialect.name}

    @app.get("/api/me")
    def me(user: User = signed_in):
        return {
            "id": user.id,
            "name": user.name,
            "role": user.role,
            "approval_limit": user.approval_limit,
            "base_currency": settings.base_currency,
            "auto_approve_limit": settings.auto_approve_limit,
        }

    @app.get("/api/stats")
    def stats(s: Session = Depends(db), _: User = signed_in):
        rows = s.execute(select(Document.status, func.count()).group_by(Document.status)).all()
        by_status = {k: v for k, v in rows}
        total = sum(by_status.values())
        auto = (
            s.scalar(
                select(func.count()).where(
                    Document.approved_by == "auto", Document.status.in_(("approved", "exported"))
                )
            )
            or 0
        )
        return {
            "total": total,
            "by_status": by_status,
            "review_queue": sum(by_status.get(k, 0) for k in REVIEW_STATUSES),
            "straight_through_rate": round(auto / total, 3) if total else 0.0,
            "corrections": s.scalar(select(func.count()).select_from(Correction)) or 0,
        }

    @app.get("/api/samples")
    def samples(s: Session = Depends(db)):
        img_dir = settings.cord_dir / "images"
        ingested = set(s.scalars(select(Document.sample_id).where(Document.sample_id.is_not(None))).all())
        return (
            [
                {"sample_id": p.stem, "image_url": f"/api/samples/{p.stem}/image", "ingested": p.stem in ingested}
                for p in sorted(img_dir.glob("*.png"))
            ]
            if img_dir.exists()
            else []
        )

    @app.get("/api/samples/{sample_id}/image")
    def sample_image(sample_id: str):
        p = settings.cord_dir / "images" / f"{Path(sample_id).name}.png"
        if not p.exists():
            raise HTTPException(404, "unknown sample")
        return FileResponse(p, media_type="image/png")

    @app.post("/api/documents/from-sample")
    def from_sample(body: SampleIn, s: Session = Depends(db), _: User = signed_in):
        p = settings.cord_dir / "images" / f"{Path(body.sample_id).name}.png"
        if not p.exists():
            raise HTTPException(404, "unknown sample")
        doc = pipeline.ingest(s, svc, p.read_bytes(), p.name, "image/png", body.po_number)
        s.flush()
        return serializers.detail(doc)

    @app.post("/api/documents")
    def upload(
        file: UploadFile = File(...),
        po_number: str | None = Form(None),
        s: Session = Depends(db),
        _: User = signed_in,
    ):
        data = file.file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "file too large (max 15 MB)")
        name, pages = file.filename or "upload", 1
        try:
            media_type = sniff_image_type(data)
            if media_type is None:
                raise UploadRejected(415, "not a PDF, PNG or JPEG file")
            if media_type == "application/pdf":
                data, pages = pdf_to_png(data)
                media_type = "image/png"
            check_pixels(data)
        except UploadRejected as e:
            raise HTTPException(e.status, str(e)) from e
        doc = pipeline.ingest(s, svc, data, name, media_type, po_number)
        if pages > 1:
            pipeline.log(doc, "pages", f"{pages}-page PDF, pages stacked top to bottom")
        s.flush()
        return serializers.detail(doc)

    @app.get("/api/documents")
    def list_documents(status: str | None = None, s: Session = Depends(db), _: User = signed_in):
        q = select(Document).order_by(Document.id.desc())
        if status:
            q = q.where(Document.status == status)
        return [serializers.summary(d) for d in s.scalars(q).all()]

    @app.get("/api/review-queue")
    def review_queue(s: Session = Depends(db), _: User = signed_in):
        docs = s.scalars(select(Document).where(Document.status.in_(REVIEW_STATUSES))).all()
        out = [serializers.summary(d) for d in docs]
        return sorted(out, key=lambda d: (d["min_confidence"] if d["min_confidence"] is not None else -1, d["id"]))

    @app.get("/api/documents/{doc_id}")
    def get_document(doc_id: int, s: Session = Depends(db), _: User = signed_in):
        return serializers.detail(get_doc(doc_id, s))

    @app.get("/api/documents/{doc_id}/image")
    def document_image(doc_id: int, s: Session = Depends(db), _: User = signed_in):
        doc = get_doc(doc_id, s)
        p = Path(doc.image_path)
        if not p.exists():
            raise HTTPException(404, "image missing")
        return FileResponse(p, media_type="image/png" if p.suffix == ".png" else "image/jpeg")

    @app.patch("/api/documents/{doc_id}/fields/{name}")
    def patch_field(doc_id: int, name: str, body: FieldIn, s: Session = Depends(db), user: User = signed_in):
        doc = get_doc(doc_id, s)
        act(s, pipeline.correct_field, s, svc, doc, name, body.value, user, body.expected_version)
        return serializers.detail(doc)

    @app.patch("/api/documents/{doc_id}/line-items/{idx}")
    def patch_line(doc_id: int, idx: int, body: LineIn, s: Session = Depends(db), user: User = signed_in):
        doc = get_doc(doc_id, s)
        changes = body.model_dump(exclude={"expected_version"})
        act(s, pipeline.correct_line, s, svc, doc, idx, changes, user, body.expected_version)
        return serializers.detail(doc)

    @app.post("/api/documents/{doc_id}/approve")
    def approve(doc_id: int, body: ApproveIn, s: Session = Depends(db), user: User = signed_in):
        doc = get_doc(doc_id, s)
        act(s, pipeline.approve, s, svc, doc, user, body.override_reason, body.expected_version)
        return serializers.detail(doc)

    @app.post("/api/documents/{doc_id}/reject")
    def reject(doc_id: int, body: RejectIn, s: Session = Depends(db), user: User = signed_in):
        doc = get_doc(doc_id, s)
        act(s, pipeline.reject, svc, doc, user, body.reason, body.expected_version)
        return serializers.detail(doc)

    def batch_json(b: ExportBatch) -> dict:
        return {
            "id": b.id,
            "created_at": iso(b.created_at),
            "count": len(b.documents),
            "documents": b.documents,
            "erp_bill_ids": b.erp_bill_ids,
        }

    # Bill ids are sequential, so two exports must not interleave. The lock covers the
    # commit too. One process is enough for this demo; several API workers would need
    # SELECT ... FOR UPDATE on Postgres instead.
    export_lock = threading.Lock()

    @app.post("/api/exports")
    def create_export(s: Session = Depends(db), _: User = signed_in):
        with export_lock:
            try:
                batch = export_approved(s)
                s.commit()
            except StaleDataError as e:
                s.rollback()
                raise HTTPException(409, "an invoice changed while exporting; run the export again") from e
            return batch_json(batch)

    @app.get("/api/exports")
    def list_exports(s: Session = Depends(db), _: User = signed_in):
        return [batch_json(b) for b in s.scalars(select(ExportBatch).order_by(ExportBatch.id.desc())).all()]

    @app.get("/api/corrections")
    def corrections(s: Session = Depends(db), _: User = signed_in):
        rows = s.scalars(select(Correction).order_by(Correction.id.desc())).all()
        return [
            {
                "id": c.id,
                "document_id": c.document_id,
                "field": c.field,
                "old_value": c.old_value,
                "new_value": c.new_value,
                "reviewer": c.reviewer,
                "at": iso(c.at),
            }
            for c in rows
        ]

    @app.post("/api/purchase-orders")
    def sync_purchase_orders(body: list[PurchaseOrderIn], s: Session = Depends(db), _: User = admin):
        """Upsert POs and goods receipts, as a nightly ERP sync would. Invoices still
        waiting on a human whose PO changed, or that had no PO at all, are matched
        again: a goods receipt that arrives later releases them. Approved and
        exported invoices keep the match they were decided on."""
        created = updated = 0
        for po in body:
            row = s.get(PurchaseOrder, po.po_number)
            if row is None:
                row = PurchaseOrder(po_number=po.po_number, source_doc="erp-sync", scenario="")
                s.add(row)
                created += 1
            else:
                updated += 1
            row.vendor, row.currency = po.vendor, po.currency
            row.lines = [l.model_dump() for l in po.lines]
            row.gr_number = po.gr_number
            row.gr_lines = [g.model_dump() for g in po.gr_lines]
        s.flush()
        synced = {po.po_number for po in body}
        waiting = s.scalars(select(Document).where(Document.status.in_(REVIEW_STATUSES))).all()
        rechecked = []
        for doc in waiting:
            if doc.po_number in synced or (doc.match or {}).get("status") == "no_po":
                before = doc.status
                pipeline.rematch(s, svc, doc)
                if doc.status != before:
                    pipeline.log(doc, "rechecked", "purchase order or goods receipt updated by the ERP sync")
                    pipeline.touch(doc)
                rechecked.append(doc.id)
        return {"created": created, "updated": updated, "rechecked": rechecked}

    @app.post("/api/suppliers")
    def sync_suppliers(body: list[SupplierIn], s: Session = Depends(db), _: User = admin):
        """Upsert the supplier master from the ERP. Invoices still waiting on a human
        that have a PO are matched again, so a newly added alias clears a vendor flag."""
        created = updated = 0
        for sup in body:
            row = s.get(Supplier, sup.code)
            if row is None:
                row = Supplier(code=sup.code)
                s.add(row)
                created += 1
            else:
                updated += 1
            row.name, row.aliases = sup.name, [a for a in sup.aliases if a.strip()]
        s.flush()
        rechecked = []
        for doc in s.scalars(select(Document).where(Document.status.in_(REVIEW_STATUSES))).all():
            if doc.po_number:
                before = doc.status
                pipeline.rematch(s, svc, doc)
                if doc.status != before:
                    pipeline.log(doc, "rechecked", "supplier master updated by the ERP sync")
                    pipeline.touch(doc)
                rechecked.append(doc.id)
        return {"created": created, "updated": updated, "rechecked": rechecked}

    @app.get("/api/suppliers")
    def suppliers(s: Session = Depends(db), _: User = signed_in):
        rows = s.scalars(select(Supplier).order_by(Supplier.code)).all()
        return [{"code": r.code, "name": r.name, "aliases": r.aliases or []} for r in rows]

    @app.get("/api/purchase-orders")
    def purchase_orders(s: Session = Depends(db), _: User = signed_in):
        return [
            {
                "po_number": p.po_number,
                "vendor": p.vendor,
                "currency": p.currency,
                "gr_number": p.gr_number,
                "lines": p.lines,
                "total": round(sum(l["quantity"] * l["unit_price"] for l in p.lines), 2),
            }
            for p in s.scalars(select(PurchaseOrder).order_by(PurchaseOrder.po_number)).all()
        ]

    @app.get("/mock-erp/bills")
    def erp_bills(s: Session = Depends(db), _: User = signed_in):
        return [
            {
                "bill_id": b.bill_id,
                "idempotency_key": b.idempotency_key,
                "payload": b.payload,
                "received_at": iso(b.received_at),
            }
            for b in MockErp(s).list_bills()
        ]

    return app


# Module-level app for `uvicorn app.main:app`. Guarded so importing app.main in
# tests doesn't create the default SQLite file.
def __getattr__(name: str):
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(name)
