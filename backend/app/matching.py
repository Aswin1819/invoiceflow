"""3-way match: invoice vs purchase order (what we agreed to buy) vs goods
receipt (what actually arrived).

Rules (typical AP policy, simplified):
  * every invoice line must map to a PO line              -> else "not_on_po"
  * invoice unit price within tolerance of the PO price   -> else "price_mismatch"
  * invoiced quantity <= quantity received                -> else "qty_over_received"

Finding the PO: if the uploader typed a PO number we use it. Otherwise we score
every open PO by how well its line descriptions overlap the invoice's and pick the
best one above a floor. The score becomes the confidence of the `po_number` field,
so a shaky auto-match goes to a human like any other low-confidence field.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .money import close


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


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 1 and not w.isdigit()}


def similarity(a: str, b: str) -> float:
    """Token Jaccard. Crude but explainable, and fine for short item names."""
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


def three_way_match(lines: list[InvoiceLine], po: dict | None, price_tolerance: float) -> dict:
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
    used: set[int] = set()
    out, issues = [], []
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
        status = "ok"
        if price is not None and not close(price, pl["unit_price"], rel=price_tolerance, abs_=1.0):
            status = "price_mismatch"
            issues.append(f"'{l.description}': invoiced {price:,.0f} vs PO {pl['unit_price']:,.0f} per unit")
        elif (l.quantity or 1) > rq:
            status = "qty_over_received"
            issues.append(f"'{l.description}': invoiced {l.quantity or 1:g} but only {rq:g} received")
        out.append(_row(l, pl, rq, status))
    return {
        "status": "matched" if not issues else "mismatch",
        "po_number": po["po_number"],
        "gr_number": po.get("gr_number"),
        "vendor": po.get("vendor"),
        "lines": out,
        "issues": issues,
    }


def _row(l: InvoiceLine, pl: dict | None, rq: float | None, status: str) -> dict:
    return {
        "description": l.description,
        "invoice_qty": l.quantity,
        "po_qty": pl["quantity"] if pl else None,
        "received_qty": rq,
        "invoice_price": l.effective_unit_price,
        "po_price": pl["unit_price"] if pl else None,
        "status": status,
    }
