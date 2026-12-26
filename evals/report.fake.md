# InvoiceFlow+ evaluation report

_Generated 2026-12-26 09:13 UTC by `evals/run_eval.py`._

- **Dataset:** CORD-v2 test split (naver-clova-ix/cord-v2, CC-BY-4.0) — 100 real receipts with human-verified OCR and labels.
- **LLM system:** fake (offline stand-in: regex baseline + validation; NOT Claude)
- **Review threshold:** 0.85 (discount 0.95, invoice_date 0.75) (values below it go to a human)
- **3-way match truth:** POs/goods receipts are *derived* from the receipts with injected discrepancies (`scripts/derive_pos.py`); the match numbers test our matching logic, not real supplier data.

> ⚠️ No Claude login or ANTHROPIC_API_KEY was available, so the 'LLM' column is the offline FAKE client (the regex baseline passed through the same validation/routing). It proves the pipeline and metrics run end to end; it says nothing about Claude's accuracy. Run `python evals/run_eval.py --llm claude_code` (Claude login) or `--llm anthropic` (API key) for real numbers.

> **Projected** cost for claude-sonnet-5-6 (estimate, not measured): about $0.0099 per receipt (~2,944 input tokens incl. the image). See `estimate_claude_cost()` for the assumptions.

## Headline

| Metric | Baseline (OCR + regex) | LLM: fake |
|---|---|---|
| Header field accuracy (printed fields) | 80.8% | 80.8% |
| Header field accuracy (incl. correctly-absent) | 91.2% | 91.2% |
| Line-item F1 | 80.4% | 80.4% |
| Line-item precision / recall | 79.9% / 80.9% | 79.9% / 80.9% |
| Docs fully correct | 40.0% | 40.0% |
| Auto-accepted (no human) | 32.0% | 79.2% |
| **Errors among auto-accepted values** | 3.7% | 5.4% |
| 3-way match outcome accuracy | 59.6% | 59.6% |
| 3-way match accuracy on gold lines (oracle) | 96.0% | 96.0% |
| Cost per document | $0.0000 | $0.0000 |
| Latency p50 / p95 | 0 ms / 1 ms | 0 ms / 1 ms |
| Tokens in / out per doc | 0 / 0 | 0 / 0 |
| Extraction errors | 0 | 0 |

## Per-field accuracy (printed fields only)

| Field | Printed on | Baseline (OCR + regex) | LLM: fake |
|---|---|---|---|
| subtotal | 65 docs | 81.5% | 81.5% |
| tax | 41 docs | 90.2% | 90.2% |
| service_charge | 12 docs | 83.3% | 83.3% |
| discount | 6 docs | 16.7% | 16.7% |
| total | 95 docs | 80.0% | 80.0% |

## 3-way match confusion (LLM system)

| Injected scenario | Expected | Predicted outcomes |
|---|---|---|
| clean | matched | matched: 40, mismatch: 18, no_po: 14 |
| no_po | no_po | mismatch: 1, no_po: 4 |
| not_on_po | mismatch | mismatch: 1, no_po: 1 |
| price_mismatch | mismatch | mismatch: 3, no_po: 4 |
| short_receipt | mismatch | mismatch: 11, no_po: 2 |

## Worst documents (LLM system)

- `cord-test-039` lines 0/3 correct (2 predicted); discount: got 1555200 want None
- `cord-test-000` lines 0/1 correct (1 predicted); discount: got None want -60000; total: got None want 60000
- `cord-test-012` lines 0/2 correct (4 predicted); total: got None want 120000
- `cord-test-017` lines 4/6 correct (4 predicted); discount: got None want 0
- `cord-test-024` lines 0/3 correct (5 predicted); header ok

## How to read this

- *Errors among auto-accepted values* is the risk metric: wrong numbers that would reach the accounting system without review. Lower the threshold and STP goes up but so does this.
- The oracle match row runs the same matcher on ground-truth lines. If it is below 100%, the gap is a matching-logic limitation; the difference between it and the LLM row is caused by extraction.
- Re-run: `python evals/run_eval.py` (see README). Raw per-document results: `evals/results/*.json`.
