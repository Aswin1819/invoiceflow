# Decisions

These are the choices a client or a tech lead would normally make. For each one: the options,
a short pros/cons score (+ good, − bad), what I picked, and why. Ordered roughly by how much
each one shapes the system.

---

## D1. Dataset: CORD-v2 test split (not SROIE, not both)

| Option | For | Against |
|---|---|---|
| **CORD-v2 test (100 receipts)** | + CC-BY-4.0, clean parquet on Hugging Face · + word-level OCR **with boxes** (gives citations) · + line items with qty/price (needed for 3-way match) · + held-out split | − Indonesian receipts, not B2B invoices · − store names anonymised, so no vendor/date fields |
| SROIE (Kaggle/HF mirrors) | + company, date, address, total (more invoice-like) | − no line items, so 3-way match is impossible · − licence is unclear on most mirrors |
| Both | + more fields | − two normalisers, two evals, twice the explaining, for a demo |

**Picked CORD.** The 3-way match needs line items, and citations need word boxes. CORD has both.
The cost is that vendor and date are not extracted. That is listed as a scope cut in the brief.

## D2. OCR: use CORD's own verified OCR, with a pluggable `OcrProvider`

| Option | For | Against |
|---|---|---|
| **Dataset OCR + vision-only fallback** | + no native binaries on Windows · + the eval measures extraction, not OCR quality · + real boxes for citations | − a new, unseen image gets no token citations |
| Tesseract / RapidOCR | + works on any upload | − needs a system install (Tesseract) or ~100 MB of models · − mixes OCR errors into the extraction eval |
| Claude vision only (no OCR) | + simplest | − no reliable boxes, so citations would be guesses |

**Picked dataset OCR.** An unknown upload falls back to vision-only: Claude reads the image, no
citations, and every field goes to review. `ocr.OcrProvider` is the place to plug in Textract or
Azure Document Intelligence for production.

## D3. Citations: the model cites OCR token ids; we compute the box

The model never outputs coordinates. It returns `source_token_ids`, and we take the union of
those tokens' boxes. This is cheap, exact and checkable: we verify that the cited text really
contains the value (the "grounding" check). Asking the LLM for pixel boxes would be none of these.

## D4. Confidence: the model's self-report, capped and lifted by checks we can verify

| Option | For | Against |
|---|---|---|
| Raw LLM confidence | + free | − badly calibrated: models say 0.95 for misreads |
| Log-probs | + principled | − not exposed for structured output; not portable |
| **Self-report + deterministic checks** | + explainable reasons per field · + arithmetic is independent evidence | − hand-tuned caps (0.4 / 0.6 / 0.7 / 0.95) |

**Picked self-report + checks** (`extraction/validate.py`). These checks are what let routing
work. In the offline run, two line-item rules cut errors among auto-accepted values from 10.7%
to 5.5% (measured with `evals/run_eval.py`). One rule checks lines against the total when no
subtotal is printed. The other flags lines when there is nothing to reconcile them against, and
alone it accounts for 8.9% → 5.5%.
Every cap comes with a reason that is shown to the reviewer.

## D5. Structured output: `output_config.format` JSON schema, not tool use

The schema is written by hand in `extraction/schema.py`, so a reader sees exactly what Claude
receives, and it stays inside the JSON-Schema subset that structured outputs accept. Pydantic
validates every reply again, whichever client produced it. Forced tool choice is rejected by the
current Sonnet/Opus models, so tool use would have needed prompt steering anyway. Any
`stop_reason` other than `end_turn` (refusal, max_tokens, `schema_enforcement_failed`) becomes
an `ExtractionError`. The pipeline catches it and sends the document to review with every field
flagged.

## D6. Model and effort: `claude-sonnet-5-6`, effort `low`, image + OCR text

- Model: the project brief's default. Sonnet costs half as much per token as Opus, and reading
  receipts is not a reasoning-heavy task. You can switch with `INVOICEFLOW_MODEL`.
- Effort `low`: extraction is reading, not reasoning. **Unverified.** Compare `low` and `medium`
  on the eval once a key is available. This is the first knob to turn if accuracy is short.
- Sending the image as well as the OCR text costs more tokens, but helps with smudged OCR and
  layout. You can turn it off with `INVOICEFLOW_SEND_IMAGE=0`. Projected cost is about $0.008 per
  receipt (an estimate; see `evals/report.md`).
- Not done: the server-side refusal `fallbacks` beta. Receipts are a low-risk domain, and I would
  not add an untested beta parameter to the only live code path without a key to check it. A
  refusal already fails safe into the review queue.

## D7. The fake LLM client is the regex baseline in disguise

The tests need determinism, so they use a `ScriptedLLM` that sends exact replies for each
document. For the offline end-to-end runs (the app with no key, and the eval), the default fake
answers with the baseline's extraction, labelled with a confident 0.9. That keeps the whole
pipeline honest (real data, real validation, real routing) and makes no claim about Claude. The
eval report puts a warning banner on every fake run.

`ReplayClient` caches real replies in `evals/cache/`. Commit them after one live run, and CI can
re-score real Claude output for free (`--llm replay`).

## D8. Routing order: duplicate, then needs_review, then exception, then approved

A low-confidence field may be the *cause* of a match failure, so the data gets fixed first.
Calling something a business exception (a supplier pricing problem) before the numbers are
trusted would send AP clerks chasing vendors over OCR mistakes. Duplicates come before
everything else, because the one unforgivable AP error is paying twice.

## D9. 3-way match: auto-find the PO by line similarity, price-aware

Receipts carry no PO number, so `find_po` scores every PO by token-Jaccard similarity of the
line names. The similarity is halved when the unit price disagrees by more than 5%. The price
term fixed four "oracle" mismatches where two shops sell an identically named item. Oracle match
accuracy went from 87.9% to 96.0%, together with two data fixes: zero-priced lines are now kept
on POs, and goods-receipt lines are aligned by position. The score becomes the `po_number`
field's confidence, so a weak auto-match goes to review like any other doubtful field. If the
uploader types a PO number, it wins.

Not done: embeddings for item names. Jaccard is explainable and good enough at 100 documents.
Embeddings would be the next step for real supplier catalogues.

## D10. Derived POs: deterministic, seeded by doc id, with injected discrepancies

POs and goods receipts are generated from each receipt's ground truth (`scripts/derive_pos.py`),
seeded by a hash of the doc id. About 70% are clean. The rest have a price mismatch, a short
receipt, a line missing from the PO, or no PO at all. Because we know what we injected, the
match logic gets a real accuracy number. All vendor names are fictitious. This data is labelled
*derived* everywhere it appears.

## D11. Storage: one row per field and per line item; SQLite by default, Postgres in Compose

Rows instead of a JSON blob, so "which field gets corrected most?" is one SQL query. Only
portable column types are used (JSON, not JSONB). The same tests run on both databases: on
SQLite by default, on Postgres with `INVOICEFLOW_TEST_DATABASE_URL`. I verified the Postgres
run locally against an embedded Postgres 16, because Docker is not installed on this machine.

## D12. Export: idempotency key per document

`invoiceflow-<doc id>` is sent with every bill. Re-running a half-failed export returns the
existing bill instead of booking a second payable. The mock ERP has its own table and assigns
its own ids, so the boundary looks like a real integration.

## D13. Eval tooling: our own runner for metrics, promptfoo for per-case regression

promptfoo (`evals/promptfoo/`) runs our real extractor through a Python provider, with Python
assertions for each field. It gives a per-receipt pass/fail view and diffs between versions.
Corpus-level metrics (field accuracy, auto-accepted error rate, match accuracy, p95 latency,
cost) don't fit promptfoo's per-test model well. They live in a small `evals/run_eval.py`,
which also writes `report.md` and enforces the CI gate. Langfuse was rejected: it needs a hosted
account or a self-hosted server, and it adds tracing we don't need at this size.

## D14. Frontend: Next.js App Router, client components (styling superseded by D16)

Every page fetches from the API in the browser, since the API is a separate process. The
document page draws citation boxes as percentage-positioned overlays, so they scale with the
image. The first version used plain CSS to keep the learning surface small; D16 replaced it.

## D15. Local LLM backend: the user's Claude Code login, not an API key

**Need:** run real Claude locally before an API key exists, without risking an API bill.

| Option | Pros | Cons | Score |
|---|---|---|---|
| **`claude -p` subprocess (chosen)** | Uses the existing Claude Code login; no new dependency; the CLI flags make it one turn with no tools; easy to fake in tests | Text only through stdin (no image); ~1-2 s of CLI start-up per call; JSON is asked for in the prompt, not enforced | 8/10 |
| `claude-agent-sdk` (Python) | Typed messages, same auth | New dependency that also drives the CLI underneath; more surface for a one-shot call | 6/10 |
| Wait for an API key | Structured outputs, image input | Blocks real numbers; per-token cost | 4/10 |

**Choice:** `ClaudeCodeClient` in `extraction/llm.py`, selected with `LLM_PROVIDER=claude_code`
and the default under `auto` when the CLI is installed. Command:
`claude -p --output-format json --model opus --max-turns 1 --tools "" --system-prompt-file <file>
--strict-mcp-config --setting-sources "" --no-session-persistence --effort low`, prompt on stdin.
`CLAUDECODE` and `ANTHROPIC_API_KEY` are removed from its environment. The reply is checked with
the same Pydantic `Extraction` model as the API path; invalid JSON gets one retry, then
`ExtractionError` (the document fails safe to review). `is_error: true` (for example an expired
login) is an `ExtractionError` with the CLI's message.

**Tradeoffs:** cost is subscription usage, so reports show tokens, not dollars. No image means the
`claude_code` numbers measure reading OCR text; the API path can add the image later. Real eval
runs are capped at a 40-receipt subset (about 40 calls) to respect the subscription, and the
report labels which column is real Claude.

## D16. UI: Tailwind tokens and shadcn-style components (Phase 2)

**Need:** one visual system shared with the other portfolio projects (slate neutrals, Inter,
semantic colours, light and dark mode, WCAG AA), with emerald as this project's accent.

| Option | Pros | Cons | Score |
|---|---|---|---|
| **Tailwind v4 + CSS-variable tokens + hand-written shadcn-style components (chosen)** | Tokens in one file; dark mode swaps variables only; components are small local files (Button, Badge, Card, Alert, Table) with cva variants; Radix only where behaviour matters (Dialog for the mobile menu, Slot) | Utility classes are dense to read | 8/10 |
| shadcn CLI generated components | Same look, less typing | The CLI writes many files and config; a network step during setup | 6/10 |
| Keep plain CSS | Nothing new to learn | Hand-rolled dark mode and responsive tables; drifts from the shared system | 4/10 |

**Notes:** the light primary is emerald-700, not -600: white text on emerald-600 is only 3.8:1
(below AA); emerald-700 is 5.4:1. Dark mode follows the OS on first visit, then the header toggle
(stored in `localStorage`); a tiny inline script sets the class before paint so there is no light
flash.

**Revision (design-skill pass):** following the ui-ux-pro-max guidance, the tokens became three
layers (primitive OKLCH palette, then semantic, then component tokens) instead of one layer of
HSL channel triplets, which current shadcn treats as legacy. The audit against its accessibility
rules found and fixed:
- form-field borders at 1.5:1 (WCAG 1.4.11 asks 3:1 for a control's boundary); now slate-500
  (4.8:1 light, 3.7:1 dark);
- no pointer cursor on buttons (Tailwind v4 resets it);
- no reduced-motion handling;
- a 20 px back link below the 24 px target minimum;
- review rows that looked clickable but were not;
- an emoji-like icon on an empty state.

The palette and fonts the skill's generator proposed (Fira, green on near-black) were not used,
because the shared portfolio system fixes slate, Inter and emerald. Its style advice for
enterprise dashboards (minimal, dense, subtle 150-200 ms transitions, tabular figures) was.

## D17. Review fixes: no-line invoices, stale approvals, uploads, export race (Phase 2)

A fresh code review found real bugs. The choices made:

- **An invoice with no line items is a match failure,** not a match. Before, zero lines meant zero
  issues, so it auto-approved without anything checked against the PO.
- **`approved_by` and `override_reason` describe the current approval only.** Re-routing or
  rejecting clears them, and the STP rate counts `approved_by = 'auto'` only for documents still
  approved or exported. Before, an auto-approved invoice that a human later edited still counted.
- **Uploads** are read with a size cap before anything else, the type comes from the bytes (PIL
  decodes the header), and the handler is a plain `def` so FastAPI runs the slow LLM call in a
  worker thread instead of blocking every other request.
- **Exports** are serialised with an in-process lock that also covers the commit, because bill ids
  are sequential. Chosen over a database row lock because the demo runs one API process; the
  Postgres answer for several workers (`SELECT ... FOR UPDATE`) is noted in the code.
- **Non-finite numbers** (JSON `NaN`, `Infinity`, 400-digit strings) are refused as amounts, and a
  line edit that does not parse returns 400, like a field edit.
- **The eval gate fails on a missing metric** instead of skipping it, so a typo in a gate file
  cannot pass silently.

## D18. Cutting wrong auto-accepts: a better check before per-field thresholds

**Need:** 6.0% of the values Claude's run auto-accepted were wrong; a finance team wants well
under 1%. Re-scored only from the 40 cached real replies (no new calls).

**What the misses showed:** for each auto-accepted wrong value, confidence and reasons. 15 of
the 17 sat at exactly 0.95: values the arithmetic check had lifted. 8 were zero-amount modifier
lines ("NATA DE COCO 0", a topping under a priced drink) that CORD does not label as items. A
zero adds nothing to a sum, so "the lines add up to the subtotal" is no evidence for it, but
the rule lifted every line anyway. Correct and wrong header values share the same confidences
(0.95, 0.97, 1.0), so no per-field threshold separates them without sending the correct ones
to review too.

| Option | Auto-accepted | Wrong among them | Notes |
|---|---|---|---|
| Today (0.85 everywhere) | 92.2% | 6.0% | |
| Discount threshold 0.95 only | 90.9% | 5.4% | Barely helps alone |
| **Zero/missing-amount lines capped at 0.8 + discount 0.95 (chosen)** | **87.3%** | **2.6%** | The cap fixes a logic error; the threshold is a small extra |
| Also total 0.96 | 82.1% | 2.0% | Splits 0.95 from 0.97 on a handful of values: fitting noise |

**Choice:** `_confirm_lines()` in `validate.reconcile` lifts only lines that contributed to the
sum; a zero or missing amount is capped at 0.8 with the reason "amount is zero or missing, so the
totals check cannot confirm this line". Zero lines are real (10 of 251 labelled lines are free
plastic bags), so they go to review rather than being dropped. Thresholds are now per field
(`Thresholds`, `INVOICEFLOW_FIELD_THRESHOLDS`, default `discount=0.95`; key `line` for line
items). Discount gets the stricter threshold because its sign and which printed line it is are
where readers slip; that rests on only 4 values, so it is a default to revisit with real
corrections, not a finding. The Claude gate now also has an auto-accept floor (85%), so the
error metric cannot be bought by sending everything to review.

**Tradeoffs:** 5 points less automation for less than half the wrong values. The offline run on
all 100 receipts moved only 5.5% → 5.4%: the fake client rarely invents zero lines, so the rule
is tuned on Claude's failure mode, which is the point, but it is measured on 40 receipts.

