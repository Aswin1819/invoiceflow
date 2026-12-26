"""Export to a (mock) accounting system.

Two halves, deliberately separated:
  * MockErp       – pretends to be NetSuite/Xero. Owns its own table, assigns its
                    own bill ids, and enforces idempotency keys like real ERP APIs.
  * export_approved() – our side: picks approved invoices, maps them to the ERP's
                    bill format, sends each with an idempotency key, marks exported.

Idempotency key = "invoiceflow-<document id>". If the export crashes halfway and is
re-run, the ERP returns the existing bill instead of booking a second payable.
That is the single most important property of any AP integration.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Document, ErpBill, Event, ExportBatch, utcnow


class MockErp:
    def __init__(self, session: Session):
        self.session = session

    def create_bill(self, payload: dict, idempotency_key: str) -> str:
        existing = self.session.scalars(select(ErpBill).where(ErpBill.idempotency_key == idempotency_key)).first()
        if existing:
            return existing.bill_id
        n = (self.session.query(ErpBill).count() or 0) + 1
        bill = ErpBill(bill_id=f"BILL-{n:05d}", idempotency_key=idempotency_key, payload=payload)
        self.session.add(bill)
        self.session.flush()
        return bill.bill_id

    def list_bills(self) -> list[ErpBill]:
        return list(self.session.scalars(select(ErpBill).order_by(ErpBill.received_at)).all())


def to_bill(doc: Document) -> dict:
    """An approved credit note is booked as a vendor credit (it lowers what we owe),
    never as a bill to pay."""
    f = {x.name: x.value for x in doc.fields}
    credit = f.get("document_type") == "credit_note"
    return {
        "type": "vendor_credit" if credit else "bill",
        "vendor": doc.vendor or f.get("supplier_name"),
        "supplier_invoice_number": f.get("invoice_number"),
        "invoice_date": f.get("invoice_date"),
        "po_number": doc.po_number,
        "currency": doc.currency,
        "subtotal": f.get("subtotal"),
        "tax": f.get("tax"),
        "service_charge": f.get("service_charge"),
        "discount": f.get("discount"),
        "total": f.get("total"),
        "lines": [
            {"description": li.description, "quantity": li.quantity, "unit_price": li.unit_price, "amount": li.amount}
            for li in doc.line_items
        ],
        "source_document": doc.id,
        "approved_by": doc.approved_by,
    }


def export_approved(session: Session) -> ExportBatch:
    erp = MockErp(session)
    docs = session.scalars(select(Document).where(Document.status == "approved").order_by(Document.id)).all()
    batch = ExportBatch(documents=[], erp_bill_ids=[])
    for doc in docs:
        bill_id = erp.create_bill(to_bill(doc), idempotency_key=f"invoiceflow-{doc.id}")
        doc.status = "exported"
        doc.events.append(Event(kind="exported", detail=f"accounting bill {bill_id}", at=utcnow()))
        batch.documents = [*batch.documents, doc.id]
        batch.erp_bill_ids = [*batch.erp_bill_ids, bill_id]
    session.add(batch)
    session.flush()
    return batch
