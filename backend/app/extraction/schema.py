"""The contract between our code and the LLM: what we ask it to return.

The same JSON schema is sent to Claude as a structured-output constraint, and the
Pydantic models validate whatever comes back (from Claude, the fake client or a
replay cache) before anything touches the database.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

HEADER_FIELDS = ["subtotal", "tax", "service_charge", "discount", "total"]
FIELD_LABELS = {
    "subtotal": "Subtotal",
    "tax": "Tax",
    "service_charge": "Service charge",
    "discount": "Discount",
    "total": "Total",
    "po_number": "PO number",
}


class ExtractedValue(BaseModel):
    value: str | None = Field(description="Amount exactly as printed, or null if absent")
    confidence: float = Field(ge=0, le=1)
    source_token_ids: list[int] = Field(default_factory=list)


class ExtractedLine(BaseModel):
    description: str
    quantity: str | None = None
    unit_price: str | None = None
    amount: str | None = None
    confidence: float = Field(ge=0, le=1)
    source_token_ids: list[int] = Field(default_factory=list)


class Extraction(BaseModel):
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
    "required": [*HEADER_FIELDS, "line_items"],
    "additionalProperties": False,
}
