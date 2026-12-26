# InvoiceFlow+ evaluation report

_Generated 2026-12-26 09:14 UTC by `evals/run_eval.py`._

- **Dataset:** CORD-v2 test split (naver-clova-ix/cord-v2, CC-BY-4.0) — 40 real receipts with human-verified OCR and labels.
- **LLM system:** claude_code:opus (real Claude replies replayed from evals/cache, no calls)
- **Review threshold:** 0.85 (discount 0.95, invoice_date 0.75) (values below it go to a human)
- **3-way match truth:** POs/goods receipts are *derived* from the receipts with injected discrepancies (`scripts/derive_pos.py`); the match numbers test our matching logic, not real supplier data.

- **Subset:** first 40 of the 100 receipts (sorted by id); both columns use the same receipts.

## Headline

| Metric | Baseline (OCR + regex) | LLM: claude_code:opus |
|---|---|---|
| Header field accuracy (printed fields) | 80.0% | 98.9% |
| Header field accuracy (incl. correctly-absent) | 90.0% | 96.5% |
| Line-item F1 | 79.6% | 89.8% |
| Line-item precision / recall | 78.4% / 80.8% | 86.1% / 93.9% |
| Docs fully correct | 42.5% | 65.0% |
| Auto-accepted (no human) | 34.1% | 87.7% |
| **Errors among auto-accepted values** | 6.8% | 3.0% |
| 3-way match outcome accuracy | 56.4% | 84.6% |
| 3-way match accuracy on gold lines (oracle) | 94.9% | 94.9% |
| Cost per document | $0.0000 | Claude subscription (no per-call $) |
| Latency p50 / p95 | 0 ms / 0 ms | 9612 ms / 11786 ms |
| Tokens in / out per doc | 0 / 0 | 3,346 / 568 |
| Extraction errors | 0 | 0 |

## Reading the real-Claude numbers

- **Which Claude.** Every reply came from `claude-opus-5-5`: the `opus` alias as resolved by the
  Claude Code CLI on the user's subscription (`--effort low`, OCR text only, no image). 40 calls,
  0 retries needed, 0 extraction errors. The replies were recorded again on 2026-12-26, after the
  prompt and schema gained supplier, invoice number, date, currency and PO reference (D20).
- **Latency is not production latency.** Each call starts a CLI process, and the subscription was
  shared with other sessions during the run. p50 ≈ 10 s, p95 ≈ 12 s. The API path does not have
  the CLI start-up cost.
- **Cost.** Subscription usage, so no per-call dollars: about 3,300 input and 570 output tokens per
  receipt (the longer prompt and the six text fields added about 1,200). At API prices for Sonnet
  5.6 that would be roughly $0.012 per receipt.
- **What still slips through.** 8 of about 270 auto-accepted values are scored wrong (3.0%): 5
  header values and 3 line items. One is a label gap: a printed `TOTAL 20.000` on cord-test-037 that CORD
  files under `total_etc`, which `gold_from_gt()` does not map. Most of the rest are convention
  differences (for example, calling the only printed amount the total when CORD labels it the
  subtotal), where the arithmetic agrees with Claude's reading. The headline keeps the strict
  score; read the auto-accepted error rate as an upper bound.
- **How it came down from 6.0%.** The first scoring auto-accepted 92.2% of values with 6.0%
  wrong. Most of those errors were modifier lines with a zero amount (a sauce or topping under a
  priced item) that the "lines add up to the subtotal" check had lifted to 0.95, although a zero
  line adds nothing to the sum, so the check says nothing about it. Such lines are now capped at
  0.8 and go to review. Discount also has its own, stricter threshold (0.95), which sends the two
  printed "Disc -100%" lines (cord-test-031 and cord-test-033) to review. Result on the same
  cached replies: 87.3% auto-accepted, 2.6% wrong. See DECISIONS.md D18.
- **The re-recorded replies (2026-12-26).** With the new prompt: line F1 89.3% → 89.8%, 3-way
  match 82.0% → 84.6%, auto-accepted 87.3% → 87.7%, wrong among them 2.6% → 3.0% (7 → 8 values).
  The one extra wrong value is a fresh reply reading a different printed line as the subtotal; the
  0.1% arithmetic rule (D23) changes none of these numbers on the same replies (checked by
  re-scoring them with the old 1% rule). Two runs of one model differ by about this much, so read
  ±0.5 point as noise on 40 receipts.

## Per-field accuracy (printed fields only)

| Field | Printed on | Baseline (OCR + regex) | LLM: claude_code:opus |
|---|---|---|---|
| subtotal | 26 docs | 73.1% | 96.2% |
| tax | 17 docs | 94.1% | 100.0% |
| service_charge | 6 docs | 100.0% | 100.0% |
| discount | 4 docs | 25.0% | 100.0% |
| total | 37 docs | 81.1% | 100.0% |

## 3-way match confusion (LLM system)

| Injected scenario | Expected | Predicted outcomes |
|---|---|---|
| clean | matched | matched: 26, mismatch: 5 |
| no_po | no_po | mismatch: 1, no_po: 1 |
| not_on_po | mismatch | mismatch: 1 |
| price_mismatch | mismatch | mismatch: 2 |
| short_receipt | mismatch | mismatch: 3 |

## Worst documents (LLM system)

- `cord-test-039` lines 0/3 correct (3 predicted); total: got 3112800 want None
- `cord-test-012` lines 0/2 correct (2 predicted); header ok
- `cord-test-009` lines 1/1 correct (1 predicted); total: got 36000 want None
- `cord-test-018` lines 1/1 correct (1 predicted); subtotal: got 156000 want None
- `cord-test-026` lines 2/3 correct (3 predicted); header ok

## How to read this

- *Errors among auto-accepted values* is the risk metric: wrong numbers that would reach the accounting system without review. Lower the threshold and STP goes up but so does this.
- The oracle match row runs the same matcher on ground-truth lines. If it is below 100%, the gap is a matching-logic limitation; the difference between it and the LLM row is caused by extraction.
- Re-run: `python evals/run_eval.py` (see README). Raw per-document results: `evals/results/*.json`.
