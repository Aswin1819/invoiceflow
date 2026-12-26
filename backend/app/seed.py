"""Load the derived purchase orders into the database (idempotent).

`no_po` scenarios are skipped on purpose: those invoices must arrive with no PO.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy.orm import Session

from .models import PurchaseOrder


def seed_purchase_orders(session: Session, path: Path) -> int:
    if not path.exists():
        return 0
    added = 0
    for po in json.loads(path.read_text("utf-8")):
        if po["scenario"] == "no_po" or session.get(PurchaseOrder, po["po_number"]):
            continue
        session.add(
            PurchaseOrder(
                po_number=po["po_number"],
                vendor=po["vendor"],
                currency=po.get("currency", "IDR"),
                lines=po["lines"],
                gr_number=po["gr_number"],
                gr_lines=po["gr_lines"],
                source_doc=po["source_doc"],
                scenario=po["scenario"],
            )
        )
        added += 1
    return added
