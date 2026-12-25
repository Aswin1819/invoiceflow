"""promptfoo python assertions: compare one extraction to CORD ground truth.

Each `get_assert_*` returns {"pass", "score", "reason"} so promptfoo's web viewer
shows *which* field was wrong, per receipt.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_settings  # noqa: E402
from app.cord import gold_from_gt  # noqa: E402
from app.money import fmt, parse_amount  # noqa: E402

FIELDS = ["subtotal", "tax", "service_charge", "discount", "total"]


def _gold(context: dict) -> dict:
    cfg_dir = context.get("vars", {}).get("docs_dir")
    docs_dir = Path(cfg_dir) if cfg_dir else get_settings().cord_dir / "docs"
    if not docs_dir.is_absolute():
        docs_dir = ROOT / docs_dir
    doc = json.loads((docs_dir / f"{context['vars']['doc_id']}.json").read_text("utf-8"))
    return gold_from_gt(doc["gt_parse"])


def header_fields(output: str, context: dict) -> dict:
    data, gold = json.loads(output), _gold(context)
    wrong = []
    for f in FIELDS:
        got = fmt(parse_amount(data[f]["value"]))
        if got != gold[f]:
            wrong.append(f"{f}: got {got} want {gold[f]}")
    score = 1 - len(wrong) / len(FIELDS)
    return {"pass": not wrong, "score": score, "reason": "; ".join(wrong) or "all header fields correct"}


def total_correct(output: str, context: dict) -> dict:
    data, gold = json.loads(output), _gold(context)
    got = fmt(parse_amount(data["total"]["value"]))
    return {
        "pass": got == gold["total"],
        "score": float(got == gold["total"]),
        "reason": f"total got {got} want {gold['total']}",
    }


def line_amounts(output: str, context: dict) -> dict:
    data, gold = json.loads(output), _gold(context)
    got = sorted(parse_amount(l["amount"]) or 0 for l in data["line_items"])
    want = sorted(l["amount"] or 0 for l in gold["line_items"])
    ok = got == want
    return {"pass": ok, "score": float(ok), "reason": f"line amounts got {got} want {want}"}


def cites_evidence(output: str, context: dict) -> dict:
    """Every non-null header value must cite at least one OCR token."""
    data = json.loads(output)
    missing = [f for f in FIELDS if data[f]["value"] is not None and not data[f]["source_token_ids"]]
    return {
        "pass": not missing,
        "score": float(not missing),
        "reason": f"uncited: {missing}" if missing else "all cited",
    }
