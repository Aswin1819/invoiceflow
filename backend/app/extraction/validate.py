"""From "the model says it's 0.95 sure" to a confidence we can route on.

LLM self-reported confidence is poorly calibrated. So the score we store is the
model's number *checked against evidence we can verify ourselves*:

  1. Grounding   – the value must appear in the OCR tokens the model cited.
                   No citation -> cap 0.6. Cited text doesn't contain it -> cap 0.4.
  2. Arithmetic  – line amounts should sum to the subtotal; subtotal + tax +
                   service - discount should equal the total; qty x unit = amount.
                   A failed check caps the fields involved at 0.7.
                   A passed check lifts them to at least 0.95 (independent evidence),
                   except a line with a zero or missing amount: it adds nothing to
                   the sum, so the sum cannot vouch for it (cap 0.8).
  3. Sanity      – negative or absurd values cap at 0.3.

Every cap adds a human-readable reason, shown in the review UI, so a reviewer
knows *why* a field is in their queue. Anything below its threshold needs review;
thresholds can differ per field (see `Thresholds`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from ..money import close, fmt, parse_amount, parse_quantity
from ..ocr import OcrDocument
from .schema import HEADER_FIELDS, Extraction

LINE = "line"  # the Thresholds key for line items
UNCONFIRMED_LINE = "amount is zero or missing, so the totals check cannot confirm this line"


@dataclass(frozen=True)
class Thresholds:
    """Review thresholds: one default, optionally overridden per header field or for
    line items (key "line"). A value at or above its threshold is auto-accepted."""

    default: float = 0.85
    per_field: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        unknown = set(self.per_field) - set(HEADER_FIELDS) - {LINE}
        if unknown:
            raise ValueError(f"unknown field in review thresholds: {', '.join(sorted(unknown))}")
        for name, value in {"default": self.default, **self.per_field}.items():
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"review threshold for {name} must be between 0 and 1, got {value}")

    def for_(self, name: str) -> float:
        return self.per_field.get(name, self.default)

    def describe(self) -> str:
        extra = ", ".join(f"{k} {v}" for k, v in sorted(self.per_field.items()))
        return f"{self.default}" + (f" ({extra})" if extra else "")


@dataclass
class CheckedField:
    name: str
    value: str | None  # canonical, e.g. "45500"
    raw: str | None  # as printed
    confidence: float
    reasons: list[str] = field(default_factory=list)
    source: dict | None = None
    needs_review: bool = False
    locked: bool = False  # a human set this value; checks may not change it

    def cap(self, limit: float, reason: str) -> None:
        if self.locked:
            return
        if self.confidence > limit:
            self.confidence = limit
        if reason not in self.reasons:
            self.reasons.append(reason)

    def lift(self, floor: float) -> None:
        # Never lift a field that already failed grounding.
        if not self.reasons and not self.locked:
            self.confidence = max(self.confidence, floor)


@dataclass
class CheckedLine:
    description: str
    quantity: float | None
    unit_price: float | None
    amount: float | None
    confidence: float
    reasons: list[str] = field(default_factory=list)
    source: dict | None = None
    needs_review: bool = False
    locked: bool = False

    cap = CheckedField.cap
    lift = CheckedField.lift


def _digits(s: str | None) -> str:
    return re.sub(r"\D", "", s or "")


def _grounded(raw: str | None, source: dict | None) -> bool:
    """Do the digits of the value appear in the cited OCR text?"""
    if raw is None or source is None:
        return False
    d = _digits(raw)
    return bool(d) and d in _digits(source["text"])


def check(
    extraction: Extraction, doc: OcrDocument | None, threshold: float | Thresholds
) -> tuple[list[CheckedField], list[CheckedLine], dict]:
    fields: dict[str, CheckedField] = {}
    for name in HEADER_FIELDS:
        ev = getattr(extraction, name)
        source = doc.region(ev.source_token_ids) if doc else None
        f = CheckedField(
            name=name, value=fmt(parse_amount(ev.value)), raw=ev.value, confidence=ev.confidence, source=source
        )
        if ev.value is not None:
            if f.value is None:
                f.cap(0.3, "value is not a number")
            elif not ev.source_token_ids or source is None:
                f.cap(0.6, "no citation to the document")
            elif not _grounded(ev.value, source):
                f.cap(0.4, "value not found in the cited text")
            if f.value is not None and parse_amount(ev.value) < 0 and name != "discount":
                f.cap(0.3, "negative amount")
        fields[name] = f

    lines: list[CheckedLine] = []
    for li in extraction.line_items:
        source = doc.region(li.source_token_ids) if doc else None
        cl = CheckedLine(
            description=li.description.strip(),
            quantity=parse_quantity(li.quantity),
            unit_price=parse_amount(li.unit_price),
            amount=parse_amount(li.amount),
            confidence=li.confidence,
            source=source,
        )
        if li.amount is not None and not _grounded(li.amount, source):
            cl.cap(0.6 if source is None else 0.4, "amount not found in the cited text")
        if cl.quantity and cl.unit_price and cl.amount and not close(cl.quantity * cl.unit_price, cl.amount):
            cl.cap(0.7, "quantity x unit price != amount")
        lines.append(cl)

    # Grounding results are kept separately so the arithmetic step can be re-run
    # from scratch after a human edit (see pipeline.revalidate).
    grounded = {
        "fields": {k: (f.confidence, list(f.reasons)) for k, f in fields.items()},
        "lines": [(l.confidence, list(l.reasons)) for l in lines],
    }
    reconcile(fields, lines)
    finalize(fields.values(), lines, threshold)
    return list(fields.values()), lines, grounded


def reconcile(fields: dict[str, CheckedField], lines: list[CheckedLine]) -> None:
    """Arithmetic cross-checks. Pure function of the current values, so it is safe
    to call again whenever a reviewer changes a number."""
    v = {k: parse_amount(f.value) for k, f in fields.items()}
    line_sum = sum(l.amount for l in lines if l.amount is not None) if lines else None
    extras = (v["tax"] or 0) + (v["service_charge"] or 0) - abs(v["discount"] or 0)

    if line_sum is not None and v["subtotal"] is not None:
        if close(line_sum, v["subtotal"]):
            fields["subtotal"].lift(0.95)
            _confirm_lines(lines)
        else:
            fields["subtotal"].cap(0.7, f"line items sum to {fmt(line_sum)}, not the subtotal")
            for l in lines:
                l.cap(0.7, "line items do not sum to the subtotal")
    elif line_sum is not None and v["total"] is not None:
        # No subtotal printed: reconcile lines directly against the total.
        if close(line_sum + extras, v["total"]) or close(line_sum, v["total"]):
            _confirm_lines(lines)
        else:
            for l in lines:
                l.cap(0.7, f"line items sum to {fmt(line_sum)}, which does not explain the total")
    elif lines:
        for l in lines:
            l.cap(0.8, "no subtotal or total to reconcile line items against")

    if v["total"] is not None:
        base = v["subtotal"] if v["subtotal"] is not None else line_sum
        if base is not None:
            expected = base + extras
            # Some receipts print prices tax-inclusive, so subtotal == total is also consistent.
            if close(expected, v["total"]) or close(base, v["total"]):
                fields["total"].lift(0.95)
            else:
                fields["total"].cap(0.7, f"subtotal + tax + service - discount = {fmt(expected)}, not the total")
    else:
        fields["total"].cap(0.3, "no total found")


def _confirm_lines(lines: list[CheckedLine]) -> None:
    """The line amounts add up: evidence for every line that contributed to the sum."""
    for l in lines:
        if l.amount:
            l.lift(0.95)
        else:
            l.cap(0.8, UNCONFIRMED_LINE)


def finalize(fields: Iterable[CheckedField], lines: Iterable[CheckedLine], threshold: float | Thresholds) -> None:
    t = threshold if isinstance(threshold, Thresholds) else Thresholds(threshold)
    for f in fields:
        f.needs_review = f.confidence < t.for_(f.name) and not f.locked
    for l in lines:
        l.needs_review = l.confidence < t.for_(LINE) and not l.locked
