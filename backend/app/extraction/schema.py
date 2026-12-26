"""The contract between our code and the LLM: what we ask it to return.

The same JSON schema is sent to Claude as a structured-output constraint, and the
Pydantic models validate whatever comes back (from Claude, the fake client or a
replay cache) before anything touches the database.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

HEADER_FIELDS = ["subtotal", "tax", "service_charge", "discount", "total"]  # amounts
# Text fields that identify the document. Absent on most CORD receipts (null), always
# on real supplier invoices: the invoice number drives duplicate detection, the
# currency drives tolerances and approval limits, the type keeps credit notes out of
# the payment run.
TEXT_FIELDS = ["document_type", "supplier_name", "invoice_number", "invoice_date", "currency", "po_reference"]
DOCUMENT_TYPES = ("invoice", "credit_note", "receipt", "other")
FIELD_LABELS = {
    "document_type": "Document type",
    "supplier_name": "Supplier",
    "invoice_number": "Invoice number",
    "invoice_date": "Invoice date",
    "currency": "Currency",
    "po_reference": "PO printed on invoice",
    "subtotal": "Subtotal",
    "tax": "Tax",
    "service_charge": "Service charge",
    "discount": "Discount",
    "total": "Total",
    "po_number": "PO number",
}


class ExtractedValue(BaseModel):
    value: str | None = Field(description="Value exactly as printed, or null if absent")
    confidence: float = Field(ge=0, le=1)
    source_token_ids: list[int] = Field(default_factory=list)


def _absent() -> ExtractedValue:
    return ExtractedValue(value=None, confidence=1.0, source_token_ids=[])


class ExtractedLine(BaseModel):
    description: str
    quantity: str | None = None
    unit_price: str | None = None
    amount: str | None = None
    confidence: float = Field(ge=0, le=1)
    source_token_ids: list[int] = Field(default_factory=list)


class Extraction(BaseModel):
    # Text fields default to "absent" so replies recorded before they existed (and the
    # regex baseline, which never reads them) still validate.
    document_type: ExtractedValue = Field(default_factory=_absent)
    supplier_name: ExtractedValue = Field(default_factory=_absent)
    invoice_number: ExtractedValue = Field(default_factory=_absent)
    invoice_date: ExtractedValue = Field(default_factory=_absent)
    currency: ExtractedValue = Field(default_factory=_absent)
    po_reference: ExtractedValue = Field(default_factory=_absent)
    subtotal: ExtractedValue
    tax: ExtractedValue
    service_charge: ExtractedValue
    discount: ExtractedValue
    total: ExtractedValue
    line_items: list[ExtractedLine]


def _value_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "value": {"type": ["string", "null"]},
            "confidence": {"type": "number"},
            "source_token_ids": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["value", "confidence", "source_token_ids"],
        "additionalProperties": False,
    }


# Hand-written (not model_json_schema()) so it stays inside the JSON-Schema subset
# that structured outputs accept, and so a reader can see exactly what Claude gets.
EXTRACTION_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        **{name: _value_schema() for name in TEXT_FIELDS},
        **{name: _value_schema() for name in HEADER_FIELDS},
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "quantity": {"type": ["string", "null"]},
                    "unit_price": {"type": ["string", "null"]},
                    "amount": {"type": ["string", "null"]},
                    "confidence": {"type": "number"},
                    "source_token_ids": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["description", "quantity", "unit_price", "amount", "confidence", "source_token_ids"],
                "additionalProperties": False,
            },
        },
    },
    "required": [*TEXT_FIELDS, *HEADER_FIELDS, "line_items"],
    "additionalProperties": False,
}
