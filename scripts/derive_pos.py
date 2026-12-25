"""Derive purchase orders and goods receipts from the real CORD receipts.

THIS DATA IS DERIVED, NOT REAL. Public receipt datasets have no matching POs, so we
generate one PO + one goods receipt (GR) per receipt from its ground-truth items,
deterministically (seeded by the doc id), and inject known discrepancies into a
fraction of them. Because we know which discrepancy we injected, the eval can
measure whether the 3-way match catches it.

Scenarios (target share):
  clean           70%  PO and GR agree with the receipt
  price_mismatch  10%  PO unit price of one line is 10% lower than invoiced
  short_receipt   10%  GR received one unit less of one line (or none of it)
  not_on_po        5%  one receipt line is missing from the PO
  no_po            5%  no PO exists at all (invoice arrives with no PO)

Vendor names are fictitious, built from a fixed word list.

Run:  python scripts/derive_pos.py   ->  data/derived/purchase_orders.json
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.cord import gold_from_gt  # noqa: E402

DOCS = ROOT / "data" / "raw" / "cord" / "docs"
OUT = ROOT / "data" / "derived" / "purchase_orders.json"

PREFIX = ["Toko", "Warung", "Kedai", "Rumah Makan", "Kafe", "Depot"]
NAME = ["Sinar", "Maju", "Sejahtera", "Bintang", "Mulia", "Harapan", "Jaya", "Abadi", "Sentosa", "Makmur"]
SCENARIOS = [("clean", 70), ("price_mismatch", 10), ("short_receipt", 10), ("not_on_po", 5), ("no_po", 5)]


def rng_for(doc_id: str) -> random.Random:
    return random.Random(int(hashlib.sha256(doc_id.encode()).hexdigest()[:16], 16))


def pick_scenario(r: random.Random, n_lines: int) -> str:
    roll = r.uniform(0, 100)
    acc = 0
    for name, share in SCENARIOS:  # noqa: B007 - `name` is read after the loop
        acc += share
        if roll < acc:
            break
    if name == "not_on_po" and n_lines < 2:
        return "clean"  # removing the only line would make it a no_po case
    return name


def derive(doc: dict) -> dict | None:
    doc_id = doc["doc_id"]
    gold = gold_from_gt(doc["gt_parse"])
    lines = [li for li in gold["line_items"] if li["description"] and li["amount"] is not None]
    if not lines:
        return None
    r = rng_for(doc_id)
    n = int(doc_id.rsplit("-", 1)[1])
    vendor = f"{r.choice(PREFIX)} {r.choice(NAME)} {r.choice(NAME)}"
    scenario = pick_scenario(r, len(lines))
    po_lines = []
    for li in lines:
        qty = li["quantity"] or 1.0
        unit = li["unit_price"] if li["unit_price"] is not None else round(li["amount"] / qty, 2)
        po_lines.append({"description": li["description"], "quantity": qty, "unit_price": unit})
    gr_lines = [{"description": p["description"], "received_qty": p["quantity"]} for p in po_lines]

    target = r.randrange(len(po_lines))
    detail = None
    if scenario == "price_mismatch":
        po_lines[target]["unit_price"] = round(po_lines[target]["unit_price"] * 0.9, 2)
        detail = po_lines[target]["description"]
    elif scenario == "short_receipt":
        g = gr_lines[target]
        g["received_qty"] = max(0.0, g["received_qty"] - 1)
        detail = g["description"]
    elif scenario == "not_on_po":
        detail = po_lines[target]["description"]
        del po_lines[target]
        del gr_lines[target]

    return {
        "po_number": f"PO-2026-{1000 + n}",
        "vendor": vendor,
        "lines": po_lines,
        "gr_number": f"GR-2026-{1000 + n}",
        "gr_lines": gr_lines,
        "source_doc": doc_id,
        "scenario": scenario,
        "scenario_line": detail,
    }


def main() -> None:
    if not DOCS.exists():
        sys.exit("run scripts/fetch_data.py first")
    pos = []
    for p in sorted(DOCS.glob("*.json")):
        po = derive(json.loads(p.read_text("utf-8")))
        if po:
            pos.append(po)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    # no_po scenarios are kept in the file (so the eval knows the expected answer)
    # but flagged; the seeder does not load them into the PO table.
    OUT.write_text(json.dumps(pos, indent=1, ensure_ascii=False), "utf-8")
    counts: dict[str, int] = {}
    for po in pos:
        counts[po["scenario"]] = counts.get(po["scenario"], 0) + 1
    print(f"[done] {len(pos)} POs -> {OUT}  scenarios={counts}")


if __name__ == "__main__":
    main()
