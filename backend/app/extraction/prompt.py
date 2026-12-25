"""Building the extraction prompt.

The OCR tokens are rendered one printed line per row, each token prefixed with its
id: `[17]TOTAL [18]45.500`. The model must cite ids, which is what lets us draw a
box around the evidence for every value and check the value really is there.
"""

from __future__ import annotations

from ..ocr import OcrDocument

SYSTEM_PROMPT = """You extract accounts-payable data from photographed purchase receipts.

You get OCR tokens, each written as [id]text, one printed line per row, and usually the image.
Return JSON matching the schema:
- subtotal, tax, service_charge, discount, total: the amount exactly as printed (keep the
  receipt's own separators, e.g. "45.500"), or null if the receipt does not show it.
  "tax" covers PPN/PB1/VAT lines. "total" is the final amount due, not cash tendered or change.
- line_items: every purchased item, in printed order. quantity, unit_price and amount as printed,
  null when not shown. amount is the line total. Do not list modifiers/sub-items with no price
  as separate lines; fold them into the description.
- source_token_ids: the ids of the tokens that contain the value (for line items: the
  description and amount tokens). Never cite tokens that do not contain the value.
- confidence: your probability (0-1) that the value is exactly right. Use < 0.7 when the
  print is unclear, the layout is ambiguous, or you inferred rather than read the value.
Never invent values. If a field is absent, value null, confidence 1.0, no tokens."""


def render_tokens(doc: OcrDocument) -> str:
    return "\n".join(" ".join(f"[{t.id}]{t.text}" for t in row) for row in doc.lines())


def user_prompt(doc: OcrDocument | None) -> str:
    if doc is None or not doc.tokens:
        return (
            "No OCR is available for this document. Read the image directly. "
            "Use empty source_token_ids everywhere and lower your confidence accordingly."
        )
    return f"OCR tokens:\n{render_tokens(doc)}"
