"""Normalising CORD ground truth into our field names.

CORD's `gt_parse` is nested and irregular: `menu` is a dict when the receipt has
one item and a list otherwise; any value can itself be a list when the receipt
prints it twice. This module is the single place that knows those quirks. Both the
eval (gold labels) and the PO generator (derived purchase orders) use it.
"""

from __future__ import annotations

from .money import fmt, parse_amount, parse_quantity


def _first(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v


def _as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _text(v) -> str:
    if isinstance(v, list):
        return " ".join(str(x) for x in v)
    return "" if v is None else str(v)


def gold_from_gt(gt: dict) -> dict:
    sub = gt.get("sub_total") or {}
    tot = gt.get("total") or {}
    if isinstance(sub, list):
        sub = sub[0] if sub else {}
    if isinstance(tot, list):
        tot = tot[0] if tot else {}

    def amt(d: dict, *keys: str) -> str | None:
        for k in keys:
            if d.get(k) is not None:
                return fmt(parse_amount(_first(d[k])))
        return None

    items = []
    for m in _as_list(gt.get("menu")):
        if not isinstance(m, dict):
            continue
        qty = parse_quantity(_first(m.get("cnt")))
        amount = parse_amount(_first(m.get("price")))
        unit = parse_amount(_first(m.get("unitprice")))
        items.append(
            {
                "description": _text(m.get("nm")).strip(),
                "quantity": qty,
                "unit_price": unit,
                "amount": amount,
            }
        )
    return {
        "subtotal": amt(sub, "subtotal_price"),
        "tax": amt(sub, "tax_price"),
        "service_charge": amt(sub, "service_price"),
        "discount": amt(sub, "discount_price"),
        "total": amt(tot, "total_price"),
        "line_items": items,
    }
