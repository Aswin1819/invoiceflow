## Reading the real-Claude numbers

- **Which Claude.** Every reply came from `claude-opus-5-5`: the `opus` alias as resolved by the
  Claude Code CLI on the user's subscription (`--effort low`, OCR text only, no image). 40 calls,
  0 retries needed, 0 extraction errors.
- **Latency is not production latency.** Each call starts a CLI process, and the subscription was
  shared with several other sessions during the run. p50 ≈ 11 s; the p95 of ≈ 50 s comes from a
  few calls that waited. The API path does not have the CLI start-up cost.
- **Cost.** Subscription usage, so no per-call dollars: about 2,300 input and 370 output tokens per
  receipt. At API prices for Sonnet 5.6 that would be roughly $0.008 per receipt.
- **Some "errors" are label gaps.** Of the 7 auto-accepted header values scored wrong, 3 are
  cases where Claude read a value that the CORD labels leave out: a printed "Disc -100%" line on
  cord-test-031 and cord-test-033, and a printed `TOTAL 20.000` on cord-test-037 that CORD files
  under `total_etc`, which `gold_from_gt()` does not map. Three more are convention differences
  (for example, calling the only printed amount the total when CORD labels it the subtotal).
  The headline keeps the strict score; read the auto-accepted error rate as an upper bound.
- **The rest are line items.** 10 auto-accepted line values were wrong, mostly how items with
  modifiers or repeated names are split. That is the next thing to improve (prompt examples, or a
  lines-vs-subtotal check that also caps line confidence when it fails).
