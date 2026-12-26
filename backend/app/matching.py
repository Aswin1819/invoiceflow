"""3-way match: invoice vs purchase order (what we agreed to buy) vs goods
receipt (what actually arrived).

Rules (typical AP policy, simplified):
  * the invoice is in the PO's currency                   -> else an issue
  * every invoice line must map to a PO line              -> else "not_on_po"
  * invoice unit price within tolerance of the PO price   -> else "price_mismatch"
    (a share of the PO price; exactly at the limit passes)
  * invoiced quantity, plus what earlier approved invoices
    already billed on that PO line, <= quantity received  -> else "qty_over_received"
    (so two partial invoices cannot together bill more than arrived)

Finding the PO: if the uploader typed a PO number we use it. Otherwise we score
every open PO by how well its line descriptions overlap the invoice's and pick the
best one above a floor. The score becomes the confidence of the `po_number` field,
so a shaky auto-match goes to a human like any other low-confidence field.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .money import close, within_tolerance


@dataclass
class InvoiceLine:
    description: str
    quantity: float | None
    unit_price: float | None
    amount: float | None

    @property
    def effective_unit_price(self) -> float | None:
        if self.unit_price is not None:
            return self.unit_price
        if self.amount is not None:
            return self.amount / (self.quantity or 1)
        return None


# Units and pack words say how an item is counted, not what it is: suppliers add or drop
# them freely ("Takeaway box 750ml (pcs)" vs "Takeaway box 750 ml").
_UNIT_WORDS = {"pcs", "pc", "ea", "each", "unit", "units", "kg", "gr", "ml", "ltr", "lt", "cm", "mm", "oz", "qty"}


_NUMBER_UNIT = re.compile(r"(\d)(" + "|".join(sorted(_UNIT_WORDS | {"g", "l"}, key=len, reverse=True)) + r")\b")


def _words(s: str) -> set[str]:
    # "750ml" -> "750 ml" (a size, then dropped), but product codes like "HPL754DR" stay whole.
    s = _NUMBER_UNIT.sub(r"\1 \2", s.lower())
    return {w for w in re.findall(r"[a-z0-9]+", s) if len(w) > 1 and not w.isdigit() and w not in _UNIT_WORDS}


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def similarity(a: str, b: str) -> float:
    """Token Jaccard. Crude but explainable, and fine for short item names.
    OCR sometimes drops the spaces ("Takeawaybox750ml"): names that are equal once
    spaces and punctuation are removed count as identical."""
    if _squash(a) and _squash(a) == _squash(b):
        return 1.0
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _best_line(desc: str, po_lines: list[dict], used: set[int]) -> tuple[int | None, float]:
    best, best_s = None, 0.0
    for i, pl in enumerate(po_lines):
        if i in used:
            continue
        s = similarity(desc, pl["description"])
        if s > best_s:
            best, best_s = i, s
    return best, best_s


LINE_MATCH_FLOOR = 0.5
PO_MATCH_FLOOR = 0.5


def _line_score(l: InvoiceLine, p: dict) -> float:
    """Name similarity, halved when the unit price disagrees. Two vendors often sell
    "Iced Tea"; the price is what tells their POs apart."""
    s = similarity(l.description, p["description"])
    price = l.effective_unit_price
    if s and price is not None and not close(price, p["unit_price"], rel=0.05, abs_=1.0):
        s *= 0.5
    return s


def score_po(lines: list[InvoiceLine], po: dict) -> float:
    """Average best-line score, both directions, so a PO with many extra lines
    (or an invoice with many extra lines) scores lower."""
    if not lines or not po["lines"]:
        return 0.0
    fwd = sum(max(_line_score(l, p) for p in po["lines"]) for l in lines) / len(lines)
    back = sum(max(_line_score(l, p) for l in lines) for p in po["lines"]) / len(po["lines"])
    return round((fwd + back) / 2, 3)


def find_po(lines: list[InvoiceLine], pos: list[dict]) -> tuple[dict | None, float]:
    scored = sorted(((score_po(lines, po), po["po_number"], po) for po in pos), key=lambda x: (-x[0], x[1]))
    if not scored or scored[0][0] < PO_MATCH_FLOOR:
        return None, scored[0][0] if scored else 0.0
    return scored[0][2], scored[0][0]


def three_way_match(
    lines: list[InvoiceLine],
    po: dict | None,
    price_tolerance: float,
    currency: str | None = None,
    invoiced_before: dict[int, float] | None = None,
) -> dict:
    """`currency` is the invoice's (None = not printed, assume the PO's).
    `invoiced_before` maps PO line index -> quantity already billed by approved invoices."""
    if po is None:
        return {
            "status": "no_po",
            "po_number": None,
            "gr_number": None,
            "vendor": None,
            "lines": [],
            "issues": ["no purchase order matches this invoice"],
        }
    # Goods-receipt lines are aligned with PO lines by position (gr_lines[i] is
    # what arrived of lines[i]); descriptions can repeat on one PO.
    gr = po.get("gr_lines") or []
    before = invoiced_before or {}
    po_currency = po.get("currency") or currency
    used: set[int] = set()
    out, issues = [], []
    if currency and po_currency and currency.upper() != po_currency.upper():
        issues.append(f"invoice is in {currency.upper()} but {po['po_number']} is in {po_currency.upper()}")
    if not lines:
        # Nothing to compare, so the match cannot pass: a human must check it.
        issues.append(f"no line items were read, so nothing could be checked against {po['po_number']}")
    for l in lines:
        idx, s = _best_line(l.description, po["lines"], used)
        if idx is None or s < LINE_MATCH_FLOOR:
            out.append(_row(l, None, None, "not_on_po"))
            issues.append(f"'{l.description}' is not on {po['po_number']}")
            continue
        used.add(idx)
        pl = po["lines"][idx]
        rq = gr[idx]["received_qty"] if idx < len(gr) else 0.0
        price = l.effective_unit_price
        billed = before.get(idx, 0.0)
        status = "ok"
        if price is not None and not within_tolerance(price, pl["unit_price"], price_tolerance, po_currency):
            status = "price_mismatch"
            issues.append(f"'{l.description}': invoiced {_n(price)} vs PO {_n(pl['unit_price'])} per unit")
        elif (l.quantity or 1) + billed > rq + 1e-9:
            status = "qty_over_received"
            if billed:
                issues.append(
                    f"'{l.description}': invoiced {l.quantity or 1:g}, but {billed:g} of the {rq:g} received"
                    " were already billed"
                )
            else:
                issues.append(f"'{l.description}': invoiced {l.quantity or 1:g} but only {rq:g} received")
        out.append(_row(l, pl, rq, status, idx, billed))
    return {
        "status": "matched" if not issues else "mismatch",
        "po_number": po["po_number"],
        "gr_number": po.get("gr_number"),
        "vendor": po.get("vendor"),
        "currency": po_currency,
        "lines": out,
        "issues": issues,
    }


def _n(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".") if not float(v).is_integer() else f"{v:,.0f}"


def _row(
    l: InvoiceLine, pl: dict | None, rq: float | None, status: str, idx: int | None = None, billed: float = 0.0
) -> dict:
    return {
        "po_line": idx,
        "billed_before": billed,
        "description": l.description,
        "invoice_qty": l.quantity,
        "po_qty": pl["quantity"] if pl else None,
        "received_qty": rq,
        "invoice_price": l.effective_unit_price,
        "po_price": pl["unit_price"] if pl else None,
        "status": status,
    }
