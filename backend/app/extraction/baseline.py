"""The non-LLM baseline: OCR tokens + keyword rules + regex.

This is what many AP teams already have (template/regex rules). It exists so the
eval can answer the question a buyer actually asks: "how much better than what we
have is the LLM, and is that worth the cost?"

It returns the same `Extraction` shape as the LLM so the eval and the pipeline
treat both identically.
"""

from __future__ import annotations

import re

from ..money import parse_amount
from ..ocr import OcrDocument, Token
from .schema import ExtractedLine, ExtractedValue, Extraction

# Order matters: the first rule whose keyword appears on a line claims it.
KEYWORDS: list[tuple[str, re.Pattern]] = [
    ("subtotal", re.compile(r"sub\s*-?\s*total|subtotal|sub\s*ttl", re.I)),
    ("tax", re.compile(r"\b(tax|ppn|pb1|pajak|vat)\b", re.I)),
    ("service_charge", re.compile(r"\b(service|svc|serv\.?\s*ch)", re.I)),
    ("discount", re.compile(r"\b(disc|discount|diskon|potongan)", re.I)),
    ("total", re.compile(r"\b(grand\s*total|total|ttl|jumlah)\b", re.I)),
]
NOT_TOTAL = re.compile(r"\b(cash|tunai|change|kembali|qty|item|card|debit|bayar)\b", re.I)
NUMBER = re.compile(r"\d[\d.,]*\d|\d")


def _amount_token(row: list[Token]) -> Token | None:
    """Rightmost token on the line that looks like a money amount."""
    for t in reversed(row):
        if NUMBER.search(t.text) and (parse_amount(t.text) or 0) >= 100:
            return t
    return None


def extract_baseline(doc: OcrDocument) -> Extraction:
    found: dict[str, ExtractedValue] = {}
    rows = doc.lines()
    first_summary_row = len(rows)
    for i, row in enumerate(rows):
        text = " ".join(t.text for t in row)
        for name, pat in KEYWORDS:
            if not pat.search(text):
                continue
            if name == "total" and NOT_TOTAL.search(text):
                break
            tok = _amount_token(row)
            if tok and name not in found:
                found[name] = ExtractedValue(value=tok.text, confidence=0.6, source_token_ids=[tok.id])
                first_summary_row = min(first_summary_row, i)
            break

    # Line items: rows above the first summary row that have letters and end in an amount.
    items: list[ExtractedLine] = []
    for row in rows[:first_summary_row]:
        amt = _amount_token(row)
        words = [t for t in row if t is not amt and re.search(r"[A-Za-z]{2,}", t.text)]
        if not amt or not words:
            continue
        qty_tok = next((t for t in row if re.fullmatch(r"x?\d{1,2}x?", t.text, re.I)), None)
        items.append(
            ExtractedLine(
                description=" ".join(t.text for t in words),
                quantity=qty_tok.text if qty_tok else None,
                unit_price=None,
                amount=amt.text,
                confidence=0.5,
                source_token_ids=[t.id for t in words] + [amt.id],
            )
        )

    empty = ExtractedValue(value=None, confidence=0.5, source_token_ids=[])
    return Extraction(
        subtotal=found.get("subtotal", empty),
        tax=found.get("tax", empty),
        service_charge=found.get("service_charge", empty),
        discount=found.get("discount", empty),
        total=found.get("total", empty),
        line_items=items,
    )
