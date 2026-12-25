"""Copy a few real CORD receipts into backend/tests/fixtures/ so tests run offline
and in CI without downloading the dataset. CORD is CC-BY-4.0, which allows this
with attribution (see backend/tests/fixtures/ATTRIBUTION.md).

Chosen: small images, one clean receipt with a subtotal, one without, and one whose
derived PO has an injected price mismatch.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "raw" / "cord"
DST = ROOT / "backend" / "tests" / "fixtures"
DOCS = ["cord-test-034", "cord-test-063", "cord-test-091"]


def main() -> None:
    (DST / "raw" / "cord" / "docs").mkdir(parents=True, exist_ok=True)
    (DST / "raw" / "cord" / "images").mkdir(parents=True, exist_ok=True)
    for d in DOCS:
        shutil.copy(SRC / "docs" / f"{d}.json", DST / "raw" / "cord" / "docs" / f"{d}.json")
        shutil.copy(SRC / "images" / f"{d}.png", DST / "raw" / "cord" / "images" / f"{d}.png")
    pos = json.loads((ROOT / "data" / "derived" / "purchase_orders.json").read_text("utf-8"))
    keep = [p for p in pos if p["source_doc"] in DOCS]
    (DST / "derived").mkdir(exist_ok=True)
    (DST / "derived" / "purchase_orders.json").write_text(json.dumps(keep, indent=1, ensure_ascii=False), "utf-8")
    print(f"copied {len(DOCS)} docs, {len(keep)} POs -> {DST}")


if __name__ == "__main__":
    main()
