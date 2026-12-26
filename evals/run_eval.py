"""Evaluate extraction + routing + 3-way matching against CORD ground truth.

    python evals/run_eval.py                       # baseline + LLM (auto: real Claude if key set, else fake)
    python evals/run_eval.py --llm replay          # re-score cached Claude replies, no API calls
    python evals/run_eval.py --limit 20 --gate evals/gate.json

What is measured (all on the 100 real CORD test receipts, unless --limit):
  * header field accuracy  – exact numeric match after normalisation, per field.
                             "present" = only fields the receipt actually prints (harder,
                             more honest); "all" also counts correctly-null fields.
  * line items             – precision / recall / F1. A predicted line is correct when its
                             amount equals a gold line's amount and the names overlap.
  * docs fully correct     – every header field and every line right.
  * routing quality        – of fields the system would auto-accept (confidence >= threshold),
                             how many are wrong? This is the number finance cares about:
                             errors that reach the ledger without a human seeing them.
  * 3-way match accuracy   – does the match outcome (matched / mismatch / no_po) agree
                             with the discrepancy we injected into the derived POs?
                             Also run on gold lines ("oracle") to separate matching bugs
                             from extraction errors.
  * cost per document, p50/p95 latency.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_settings  # noqa: E402
from app.cord import gold_from_gt  # noqa: E402
from app.extraction.baseline import extract_baseline  # noqa: E402
from app.extraction.llm import (  # noqa: E402
    AnthropicClient,
    ClaudeCodeClient,
    ExtractionError,
    FakeLLMClient,
    LLMClient,
    ReplayClient,
    find_claude_cli,
    resolve_provider,
)
from app.extraction.schema import HEADER_FIELDS, Extraction  # noqa: E402
from app.extraction.validate import Thresholds, check  # noqa: E402
from app.matching import InvoiceLine, find_po, similarity, three_way_match  # noqa: E402
from app.ocr import tokens_from_cord  # noqa: E402

CACHE = ROOT / "evals" / "cache"
EXPECTED = {
    "clean": "matched",
    "price_mismatch": "mismatch",
    "short_receipt": "mismatch",
    "not_on_po": "mismatch",
    "no_po": "no_po",
}


# ---------------------------------------------------------------------------
def load_docs(docs_dir: Path, limit: int | None) -> list[dict]:
    paths = sorted(docs_dir.glob("*.json"))[: limit or None]
    if not paths:
        sys.exit(f"no docs in {docs_dir}; run scripts/fetch_data.py")
    return [json.loads(p.read_text("utf-8")) for p in paths]


def load_pos(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    return {po["source_doc"]: po for po in json.loads(path.read_text("utf-8"))}


def match_lines(pred: list[dict], gold: list[dict]) -> tuple[int, list[tuple[dict, dict]]]:
    """Greedy one-to-one: same amount and some name overlap."""
    used, pairs = set(), []
    for p in pred:
        for j, g in enumerate(gold):
            if j in used or p["amount"] is None or g["amount"] is None:
                continue
            if abs(p["amount"] - g["amount"]) <= 0.5 and (
                similarity(p["description"], g["description"]) > 0 or len(gold) == 1
            ):
                used.add(j)
                pairs.append((p, g))
                break
    return len(pairs), pairs


def run_system(
    name: str, docs: list[dict], extract, pos_by_doc: dict, all_pos: list[dict], threshold: Thresholds, workers: int
) -> dict:
    def one(doc: dict) -> dict:
        ocr = tokens_from_cord(doc)
        gold = gold_from_gt(doc["gt_parse"])
        t0 = time.perf_counter()
        usage = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "latency_ms": 0.0, "cached": False}
        error = None
        try:
            extraction, usage_ = extract(doc, ocr)
            usage.update(usage_)
        except (ExtractionError, ValueError) as e:
            error = str(e)[:200]
            empty = {"value": None, "confidence": 0.0, "source_token_ids": []}
            extraction = Extraction.model_validate({**{k: empty for k in HEADER_FIELDS}, "line_items": []})
        if not usage["latency_ms"]:
            usage["latency_ms"] = (time.perf_counter() - t0) * 1000
        fields, lines, _ = check(extraction, ocr, threshold, "IDR")  # CORD receipts are Indonesian
        pred_lines = [{"description": l.description, "quantity": l.quantity, "amount": l.amount} for l in lines]

        header = {}
        for f in fields:
            if f.name not in HEADER_FIELDS:
                continue  # supplier, invoice number etc. have no CORD gold labels
            g = gold[f.name]
            header[f.name] = {
                "pred": f.value,
                "gold": g,
                "correct": f.value == g,
                "conf": f.confidence,
                "auto": not f.needs_review,
            }
        n_ok, pairs = match_lines(pred_lines, gold["line_items"])
        qty_ok = sum(1 for p, g in pairs if (p["quantity"] or 1) == (g["quantity"] or 1))
        matched_preds = [p for p, _ in pairs]
        line_auto_wrong = sum(
            1 for l, pl in zip(lines, pred_lines, strict=False) if not l.needs_review and pl not in matched_preds
        )

        # 3-way match outcome vs the injected scenario
        po = pos_by_doc.get(doc["doc_id"])
        m_pred = m_oracle = expected = None
        if po:
            expected = EXPECTED[po["scenario"]]
            inv = [InvoiceLine(l.description, l.quantity, l.unit_price, l.amount) for l in lines]
            m_pred = three_way_match(inv, find_po(inv, all_pos)[0], 0.01, "IDR")["status"]
            gl = [
                InvoiceLine(g["description"], g["quantity"], g["unit_price"], g["amount"]) for g in gold["line_items"]
            ]
            m_oracle = three_way_match(gl, find_po(gl, all_pos)[0], 0.01, "IDR")["status"]

        return {
            "doc_id": doc["doc_id"],
            "error": error,
            "usage": usage,
            "header": header,
            "lines": {
                "pred": len(pred_lines),
                "gold": len(gold["line_items"]),
                "correct": n_ok,
                "qty_correct": qty_ok,
                "auto_wrong": line_auto_wrong,
                "auto": sum(not l.needs_review for l in lines),
            },
            "fully_correct": all(h["correct"] for h in header.values())
            and n_ok == len(gold["line_items"]) == len(pred_lines),
            "match": {
                "expected": expected,
                "pred": m_pred,
                "oracle": m_oracle,
                "scenario": po["scenario"] if po else None,
            },
        }

    with ThreadPoolExecutor(max_workers=workers) as ex:
        per_doc = list(ex.map(one, docs))
    return {"system": name, "per_doc": per_doc, "summary": summarise(per_doc)}


def pct(n: float, d: float) -> float | None:
    return round(n / d, 4) if d else None


def summarise(per_doc: list[dict]) -> dict:
    n = len(per_doc)
    fields = {}
    for name in HEADER_FIELDS:
        hs = [d["header"][name] for d in per_doc]
        present = [h for h in hs if h["gold"] is not None]
        fields[name] = {
            "accuracy_all": pct(sum(h["correct"] for h in hs), len(hs)),
            "accuracy_present": pct(sum(h["correct"] for h in present), len(present)),
            "present": len(present),
        }
    allh = [h for d in per_doc for h in d["header"].values()]
    present = [h for h in allh if h["gold"] is not None]
    auto = [h for h in allh if h["auto"]]
    pred = sum(d["lines"]["pred"] for d in per_doc)
    gold = sum(d["lines"]["gold"] for d in per_doc)
    ok = sum(d["lines"]["correct"] for d in per_doc)
    p, r = pct(ok, pred) or 0.0, pct(ok, gold) or 0.0
    lat = sorted(d["usage"]["latency_ms"] for d in per_doc)
    costs = [d["usage"]["cost_usd"] for d in per_doc]
    m = [d["match"] for d in per_doc if d["match"]["expected"]]
    line_auto = sum(d["lines"]["auto"] for d in per_doc)
    return {
        "documents": n,
        "errors": sum(1 for d in per_doc if d["error"]),
        "header_accuracy_present": pct(sum(h["correct"] for h in present), len(present)),
        "header_accuracy_all": pct(sum(h["correct"] for h in allh), len(allh)),
        "fields": fields,
        "line_precision": round(p, 4),
        "line_recall": round(r, 4),
        "line_f1": round(2 * p * r / (p + r), 4) if p + r else 0.0,
        "line_qty_accuracy": pct(sum(d["lines"]["qty_correct"] for d in per_doc), ok),
        "docs_fully_correct": pct(sum(d["fully_correct"] for d in per_doc), n),
        "auto_accept_rate": pct(len(auto) + line_auto, len(allh) + pred),
        "auto_accepted_error_rate": pct(
            sum(not h["correct"] for h in auto) + sum(d["lines"]["auto_wrong"] for d in per_doc), len(auto) + line_auto
        ),
        "match_accuracy": pct(sum(x["pred"] == x["expected"] for x in m), len(m)),
        "match_accuracy_oracle": pct(sum(x["oracle"] == x["expected"] for x in m), len(m)),
        "latency_p50_ms": round(statistics.median(lat), 1) if lat else None,
        "latency_p95_ms": round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 1) if lat else None,
        "cost_per_doc_usd": round(sum(costs) / n, 5) if n else None,
        "cost_total_usd": round(sum(costs), 4),
        "input_tokens_per_doc": round(sum(d["usage"]["input_tokens"] for d in per_doc) / n) if n else 0,
        "output_tokens_per_doc": round(sum(d["usage"]["output_tokens"] for d in per_doc) / n) if n else 0,
        "cached_replies": sum(1 for d in per_doc if d["usage"].get("cached")),
        "billing": "subscription" if any(d["usage"].get("billing") == "subscription" for d in per_doc) else "api",
        "llm_calls": sum(1 for d in per_doc if not d["usage"].get("cached") and d["usage"].get("model")),
    }


# ---------------------------------------------------------------------------
def baseline_extract(doc: dict, ocr):
    return extract_baseline(ocr), {}


def llm_extract_fn(client: LLMClient, cord_dir: Path):
    def fn(doc: dict, ocr):
        img_path = cord_dir / doc["image"]
        image = img_path.read_bytes() if img_path.exists() else None
        res = client.extract(ocr, image, "image/png")
        return Extraction.model_validate(res.data), {
            "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens,
            "cost_usd": res.cost_usd,
            "latency_ms": res.latency_ms,
            "cached": res.cached,
            "billing": res.billing,
            "model": res.model,
        }

    return fn


def make_llm(kind: str, settings, replay_of: str = "claude_code") -> tuple[LLMClient, str]:
    model = settings.model
    if kind == "auto":
        kind = resolve_provider(settings)
    if kind == "fake":
        return FakeLLMClient(), "fake (offline stand-in: regex baseline + validation; NOT Claude)"
    if kind == "replay":
        key = f"claude_code:{settings.claude_code_model}" if replay_of == "claude_code" else model
        return ReplayClient(CACHE, None, key), f"{key} (real Claude replies replayed from evals/cache, no calls)"
    if kind == "anthropic":
        return ReplayClient(CACHE, AnthropicClient(model), model), f"{model} (live API, cached to evals/cache)"
    if kind == "claude_code":
        alias = settings.claude_code_model
        inner = ClaudeCodeClient(
            alias,
            cli=find_claude_cli(settings.claude_bin),
            effort=settings.claude_code_effort,
            timeout_s=settings.claude_code_timeout,
        )
        return (
            ReplayClient(CACHE, inner, f"claude_code:{alias}"),
            f"REAL Claude (`{alias}`) through the Claude Code CLI on the user's subscription; OCR text only, "
            "no image; replies cached to evals/cache",
        )
    raise SystemExit(f"unknown --llm {kind}")


def estimate_claude_cost(docs: list[dict], model: str) -> dict:
    """Rough, clearly-labelled projection used only when no real run exists.
    Image tokens ~ (w*h)/750 after the API downsizes to <=1568px long edge and
    ~1.15 MP; text ~ 3.5 chars/token; output ~ 60 tokens per line item + 250.
    Thinking tokens at effort=low are not modelled (they bill as output)."""
    from app.config import PRICING_PER_MTOK
    from app.extraction.prompt import SYSTEM_PROMPT, user_prompt
    from app.extraction.schema import EXTRACTION_JSON_SCHEMA

    pin, pout = PRICING_PER_MTOK.get(model, (0, 0))
    costs, ins = [], []
    for d in docs:
        w, h = d["width"], d["height"]
        scale = min(1.0, 1568 / max(w, h))
        w, h = w * scale, h * scale
        if w * h > 1_150_000:
            k = (1_150_000 / (w * h)) ** 0.5
            w, h = w * k, h * k
        text = len(SYSTEM_PROMPT) + len(json.dumps(EXTRACTION_JSON_SCHEMA)) + len(user_prompt(tokens_from_cord(d)))
        tin = w * h / 750 + text / 3.5
        tout = 250 + 60 * len(gold_from_gt(d["gt_parse"])["line_items"])
        ins.append(tin)
        costs.append((tin * pin + tout * pout) / 1e6)
    return {"cost_per_doc": sum(costs) / len(costs), "input_tokens": sum(ins) / len(ins)}


def fmt_pct(v) -> str:
    return "n/a" if v is None else f"{v * 100:.1f}%"


def write_report(path: Path, results: list[dict], meta: dict) -> None:
    S = [r["summary"] for r in results]
    names = [r["system"] for r in results]
    L = []
    L.append("# InvoiceFlow+ evaluation report\n")
    L.append(f"_Generated {meta['generated']} by `evals/run_eval.py`._\n")
    L.append(
        f"- **Dataset:** {meta['dataset']} — {S[0]['documents']} real receipts with human-verified OCR and labels."
    )
    L.append(f"- **LLM system:** {meta['llm_label']}")
    L.append(f"- **Review threshold:** {meta['threshold']} (values below it go to a human)")
    L.append(
        "- **3-way match truth:** POs/goods receipts are *derived* from the receipts with injected discrepancies "
        "(`scripts/derive_pos.py`); the match numbers test our matching logic, not real supplier data.\n"
    )
    if meta.get("subset"):
        L.append(f"- **Subset:** {meta['subset']}; both columns use the same receipts.\n")
    if meta.get("warning"):
        L.append(f"> ⚠️ {meta['warning']}\n")
    if meta.get("estimate"):
        e = meta["estimate"]
        L.append(
            f"> **Projected** cost for {meta['model']} (estimate, not measured): about "
            f"${e['cost_per_doc']:.4f} per receipt (~{e['input_tokens']:,.0f} input tokens incl. the image). "
            "See `estimate_claude_cost()` for the assumptions.\n"
        )
    L.append("## Headline\n")
    L.append("| Metric | " + " | ".join(names) + " |")
    L.append("|---|" + "---|" * len(names))
    rows = [
        ("Header field accuracy (printed fields)", "header_accuracy_present", fmt_pct),
        ("Header field accuracy (incl. correctly-absent)", "header_accuracy_all", fmt_pct),
        ("Line-item F1", "line_f1", fmt_pct),
        ("Line-item precision / recall", None, None),
        ("Docs fully correct", "docs_fully_correct", fmt_pct),
        ("Auto-accepted (no human)", "auto_accept_rate", fmt_pct),
        ("**Errors among auto-accepted values**", "auto_accepted_error_rate", fmt_pct),
        ("3-way match outcome accuracy", "match_accuracy", fmt_pct),
        ("3-way match accuracy on gold lines (oracle)", "match_accuracy_oracle", fmt_pct),
        ("Cost per document", None, None),
        ("Latency p50 / p95", None, None),
        ("Tokens in / out per doc", None, None),
        ("Extraction errors", "errors", str),
    ]
    for label, key, f in rows:
        if label.startswith("Line-item precision"):
            vals = [f"{fmt_pct(s['line_precision'])} / {fmt_pct(s['line_recall'])}" for s in S]
        elif label.startswith("Cost per document"):
            vals = [
                "Claude subscription (no per-call $)"
                if s.get("billing") == "subscription"
                else ("n/a" if s["cost_per_doc_usd"] is None else f"${s['cost_per_doc_usd']:.4f}")
                for s in S
            ]
        elif label.startswith("Latency"):
            vals = [f"{s['latency_p50_ms']:.0f} ms / {s['latency_p95_ms']:.0f} ms" for s in S]
        elif label.startswith("Tokens"):
            vals = [f"{s['input_tokens_per_doc']:,} / {s['output_tokens_per_doc']:,}" for s in S]
        else:
            vals = [f(s[key]) for s in S]
        L.append(f"| {label} | " + " | ".join(vals) + " |")
    notes = ROOT / "evals" / "report_notes.md"
    if notes.exists() and S[-1].get("billing") == "subscription":
        L.append("")
        L.append(notes.read_text("utf-8").strip())
    L.append("\n## Per-field accuracy (printed fields only)\n")
    L.append("| Field | Printed on | " + " | ".join(names) + " |")
    L.append("|---|---|" + "---|" * len(names))
    for name in HEADER_FIELDS:
        L.append(
            f"| {name} | {S[0]['fields'][name]['present']} docs | "
            + " | ".join(fmt_pct(s["fields"][name]["accuracy_present"]) for s in S)
            + " |"
        )
    L.append("\n## 3-way match confusion (LLM system)\n")
    llm = results[-1]["per_doc"]
    scen: dict[str, dict[str, int]] = {}
    for d in llm:
        m = d["match"]
        if m["scenario"]:
            scen.setdefault(m["scenario"], {}).setdefault(m["pred"] or "none", 0)
            scen[m["scenario"]][m["pred"] or "none"] += 1
    L.append("| Injected scenario | Expected | Predicted outcomes |")
    L.append("|---|---|---|")
    for s, c in sorted(scen.items()):
        L.append(f"| {s} | {EXPECTED[s]} | " + ", ".join(f"{k}: {v}" for k, v in sorted(c.items())) + " |")
    L.append("\n## Worst documents (LLM system)\n")
    worst = sorted(
        llm, key=lambda d: sum(h["correct"] for h in d["header"].values()) + d["lines"]["correct"] - d["lines"]["gold"]
    )[:5]
    for d in worst:
        wrong = [f"{k}: got {h['pred']} want {h['gold']}" for k, h in d["header"].items() if not h["correct"]]
        L.append(
            f"- `{d['doc_id']}` lines {d['lines']['correct']}/{d['lines']['gold']} correct "
            f"({d['lines']['pred']} predicted); "
            + ("; ".join(wrong) or "header ok")
            + (f"; error: {d['error']}" if d["error"] else "")
        )
    L.append("\n## How to read this\n")
    L.append(
        "- *Errors among auto-accepted values* is the risk metric: wrong numbers that would reach the "
        "accounting system without review. Lower the threshold and STP goes up but so does this."
    )
    L.append(
        "- The oracle match row runs the same matcher on ground-truth lines. If it is below 100%, the gap is a "
        "matching-logic limitation; the difference between it and the LLM row is caused by extraction."
    )
    L.append("- Re-run: `python evals/run_eval.py` (see README). Raw per-document results: `evals/results/*.json`.")
    path.write_text("\n".join(L) + "\n", "utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", default="auto", choices=["auto", "claude_code", "fake", "anthropic", "replay"])
    ap.add_argument(
        "--replay-of",
        default="claude_code",
        choices=["claude_code", "anthropic"],
        help="which provider's cached replies --llm replay re-scores",
    )
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--docs", type=Path, default=None)
    ap.add_argument("--pos", type=Path, default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--report", type=Path, default=ROOT / "evals" / "report.md")
    ap.add_argument(
        "--gate", type=Path, default=None, help="JSON of {metric: min} for the LLM system; exit 1 if missed"
    )
    args = ap.parse_args()

    settings = get_settings()
    docs_dir = args.docs or settings.cord_dir / "docs"
    docs = load_docs(docs_dir, args.limit)
    pos_by_doc = load_pos(args.pos or settings.derived_dir / "purchase_orders.json")
    all_pos = [p for p in pos_by_doc.values() if p["scenario"] != "no_po"]
    client, label = make_llm(args.llm, settings, args.replay_of)
    cord_dir = docs_dir.parent

    results = [
        run_system("Baseline (OCR + regex)", docs, baseline_extract, pos_by_doc, all_pos, settings.thresholds, 8),
        run_system(
            f"LLM: {client.model}",
            docs,
            llm_extract_fn(client, cord_dir),
            pos_by_doc,
            all_pos,
            settings.thresholds,
            args.workers,
        ),
    ]
    warning = None
    if isinstance(client, FakeLLMClient):
        warning = (
            "No Claude login or ANTHROPIC_API_KEY was available, so the 'LLM' column is the offline FAKE client "
            "(the regex baseline passed through the same validation/routing). It proves the pipeline "
            "and metrics run end to end; it says nothing about Claude's accuracy. "
            "Run `python evals/run_eval.py --llm claude_code` (Claude login) or `--llm anthropic` "
            "(API key) for real numbers."
        )
    meta = {
        "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "dataset": "CORD-v2 test split (naver-clova-ix/cord-v2, CC-BY-4.0)",
        "llm_label": label,
        "threshold": settings.thresholds.describe(),
        "warning": warning,
        "model": settings.model,
        "subset": f"first {len(docs)} of the 100 receipts (sorted by id)" if args.limit else None,
        "estimate": estimate_claude_cost(docs, settings.model) if isinstance(client, FakeLLMClient) else None,
    }
    out_dir = ROOT / "evals" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    for r, tag in zip(results, ["baseline", "llm"], strict=False):
        (out_dir / f"{tag}.json").write_text(json.dumps({**r, "meta": meta}, indent=1), "utf-8")
    write_report(args.report, results, meta)
    for r in results:
        s = r["summary"]
        print(
            f"{r['system']:<32} header={fmt_pct(s['header_accuracy_present'])} line_f1={fmt_pct(s['line_f1'])} "
            f"auto_err={fmt_pct(s['auto_accepted_error_rate'])} match={fmt_pct(s['match_accuracy'])} "
            f"p95={s['latency_p95_ms']}ms cost/doc=${s['cost_per_doc_usd']}"
        )
    print(f"report -> {args.report}")

    if args.gate:
        gate = json.loads(args.gate.read_text("utf-8"))
        s = results[-1]["summary"]
        failed = []
        for k, rule in gate.items():
            if k.startswith("_"):
                continue
            v = s.get(k)
            if v is None:
                failed.append(f"{k} is missing from the results")
                continue
            if "min" in rule and v < rule["min"]:
                failed.append(f"{k}={v} < {rule['min']}")
            if "max" in rule and v > rule["max"]:
                failed.append(f"{k}={v} > {rule['max']}")
        if failed:
            print("QUALITY GATE FAILED: " + "; ".join(failed))
            return 1
        print("quality gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
