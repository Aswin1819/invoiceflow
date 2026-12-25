## Reading the real-Claude numbers

- **Which Claude.** Every reply came from `claude-opus-5-5`: the `opus` alias as resolved by the
  Claude Code CLI on the user's subscription (`--effort low`, OCR text only, no image). 40 calls,
  0 retries needed, 0 extraction errors.
- **Latency is not production latency.** Each call starts a CLI process, and the subscription was
  shared with several other sessions during the run. p50 ≈ 11 s; the p95 of ≈ 50 s comes from a
  few calls that waited. The API path does not have the CLI start-up cost.
- **Cost.** Subscription usage, so no per-call dollars: about 2,300 input and 370 output tokens per
  receipt. At API prices for Sonnet 5.6 that would be roughly $0.008 per receipt.
- **What still slips through.** 7 of the 268 auto-accepted values are scored wrong: 5 header
  values and 2 line items. One is a label gap: a printed `TOTAL 20.000` on cord-test-037 that CORD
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
