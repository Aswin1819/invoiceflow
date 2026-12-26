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
