"""ORM tables.

One row per extracted field and per line item (rather than a JSON blob on the
document) so that corrections and confidence can be queried with plain SQL, e.g.
"which field do reviewers correct most?".
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    image_path: Mapped[str] = mapped_column(String(500))
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    sample_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # CORD doc id, if any
    status: Mapped[str] = mapped_column(String(32), default="needs_review", index=True)
    currency: Mapped[str] = mapped_column(String(8), default="IDR")
    vendor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    po_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    po_supplied: Mapped[bool] = mapped_column(default=False)  # uploader typed the PO
    match: Mapped[dict] = mapped_column(JSON, default=dict)
    duplicate_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duplicate_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_usage: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Optimistic locking: SQLAlchemy adds "AND version = <read>" to every UPDATE and
    # bumps it, so two reviewers saving at once cannot both win (see pipeline.touch).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"), nullable=False)

    __mapper_args__ = {"version_id_col": version}

    fields: Mapped[list[ExtractedField]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="ExtractedField.id"
    )
    line_items: Mapped[list[LineItem]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="LineItem.idx"
    )
    events: Mapped[list[Event]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="Event.id"
    )


class ExtractedField(Base):
    __tablename__ = "fields"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    needs_review: Mapped[bool] = mapped_column(default=False)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    corrected: Mapped[bool] = mapped_column(default=False)
    # Confidence/reasons after grounding but before arithmetic checks, so the
    # checks can be re-run from a clean slate after a reviewer edit.
    grounded_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    grounded_reasons: Mapped[list] = mapped_column(JSON, default=list)
    original_value: Mapped[str | None] = mapped_column(String(255), nullable=True)

    document: Mapped[Document] = relationship(back_populates="fields")


class LineItem(Base):
    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(255), default="")
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    needs_review: Mapped[bool] = mapped_column(default=False)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    corrected: Mapped[bool] = mapped_column(default=False)
    # Confidence/reasons after grounding but before arithmetic checks, so the
    # checks can be re-run from a clean slate after a reviewer edit.
    grounded_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    grounded_reasons: Mapped[list] = mapped_column(JSON, default=list)

    document: Mapped[Document] = relationship(back_populates="line_items")


class PurchaseOrder(Base):
    """Derived from the real receipts (scripts/derive_pos.py), or synced from the ERP
    (POST /api/purchase-orders; the scenarios in docs/scenarios.md use that)."""

    __tablename__ = "purchase_orders"

    po_number: Mapped[str] = mapped_column(String(64), primary_key=True)
    vendor: Mapped[str] = mapped_column(String(255))
    currency: Mapped[str] = mapped_column(String(8), default="IDR", server_default=text("'IDR'"))
    lines: Mapped[list] = mapped_column(JSON)  # [{description, quantity, unit_price}]
    gr_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    gr_lines: Mapped[list] = mapped_column(JSON, default=list)  # [{description, received_qty}]
    source_doc: Mapped[str] = mapped_column(String(64), default="")  # CORD receipt it was derived from
    scenario: Mapped[str] = mapped_column(String(32), default="")  # injected discrepancy, for evaluation


class Supplier(Base):
    """The supplier master, synced from the ERP (POST /api/suppliers): one row per
    supplier with every name it prints. See app/suppliers.py."""

    __tablename__ = "suppliers"

    code: Mapped[str] = mapped_column(String(64), primary_key=True)  # the ERP's vendor id
    name: Mapped[str] = mapped_column(String(255))
    aliases: Mapped[list] = mapped_column(JSON, default=list)  # trading names, old names, abbreviations


class Correction(Base):
    __tablename__ = "corrections"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    field: Mapped[str] = mapped_column(String(64))  # e.g. "total" or "line_items[2].amount"
    old_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    new_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    old_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    reviewer: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Event(Base):
    """Append-only audit trail per document."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped[Document] = relationship(back_populates="events")


class ExportBatch(Base):
    __tablename__ = "export_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    documents: Mapped[list] = mapped_column(JSON, default=list)
    erp_bill_ids: Mapped[list] = mapped_column(JSON, default=list)


class ErpBill(Base):
    """The *mock accounting system's* own table. In real life this lives in
    NetSuite/Xero/SAP; we only talk to it through app/erp.py."""

    __tablename__ = "mock_erp_bills"

    bill_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    payload: Mapped[dict] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
