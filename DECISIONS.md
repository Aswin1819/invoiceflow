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

## D19. Reading documents that are not in the dataset: a local OCR engine

**Need:** in the real-world pass (docs/scenarios.md) every supplier invoice failed at the first
step. OCR came only from CORD's annotations, so for any other image the default Claude Code
provider received no text and could not read it at all. The API provider could still send the
image, but without OCR tokens there are no citations, every value is capped at 0.6, and nothing
is ever auto-approved.

| Option | Citations | Install | Accuracy on the scenarios | Score |
|---|---|---|---|---|
| **RapidOCR (ONNX models in a pip wheel), CPU (chosen)** | Yes, token boxes | `pip install`, no system binary | Near-perfect on clean renders; realistic errors on the phone photo | **Best** |
| Tesseract | Yes | Native binary on every machine and in CI | Similar; weaker on low-contrast photos | Install burden |
| Send the image through the Claude Code CLI | No | None | Good reading, but no citations, so no auto-approval | Loses the core feature |
| Managed OCR (Textract, Azure Document Intelligence) | Yes | Cloud account and keys | Best | Needs an account; out of scope here |

**Choice:** `OcrService` tries the CORD lookup first, then RapidOCR (`INVOICEFLOW_OCR=auto`), one
token per detected text box, grouped into printed lines by vertical centre. The managed
services plug in at the same seam. **Tradeoffs:** about 100 MB more dependencies (OpenCV,
ONNX Runtime) and 2–5 s per page on a laptop CPU. OCR quirks are real: it sometimes drops spaces
("Takeawaybox750ml"), which the matcher now tolerates. On a tilted photo the axis-aligned boxes
put a description level with the next row's amount, so the engine now measures the page tilt
from its rotated boxes and straightens rows before grouping them (found in the third real run;
see docs/edge-cases.md).

## D20. Reading who sent the document and its number; duplicate rules

**Need:** real AP identifies a bill by supplier and invoice number, but the schema had only
amounts. That left no way to say "same number, different supplier", no currency, and no way to
tell a credit note from an invoice.

**Choice:** six text fields join the schema: `document_type` (invoice / credit_note / receipt /
other), `supplier_name`, `invoice_number`, `invoice_date`, `currency` and `po_reference`. They are
grounded like amounts: the cited text must contain the value (for currency, a printed code or
symbol: "Rp" grounds IDR). Duplicates are checked strongest evidence first:

1. identical file;
2. same normalised invoice number (`INV-0912` = `inv/0912`) from the same supplier. Legal forms
   ("PT", "Pte Ltd") are ignored. The same number from a *different* supplier is logged, not held;
3. same total and line amounts, same document type and currency, from a supplier not known to
   be different. This catches a bill re-sent under a new number, and the reason names both
   numbers.

A credit note is never the twin of an invoice.

**Invoice date threshold.** In the real runs Claude gave 0.8–0.85 on dates that OCR had glued
together ("04Dec 2026"), and each such date held an otherwise clean invoice. Options: keep 0.85
for every field (clean invoices wait for a date check); make dates never block (a wrong date is
then never seen); **a lower threshold for dates, 0.75 (chosen)**. A wrong date moves a due date
or a period, not the amount paid, and a date Claude is really unsure of (below 0.75) is still
reviewed. Set with `INVOICEFLOW_FIELD_THRESHOLDS` (default `discount=0.95,invoice_date=0.75`).

**Tradeoff:** the prompt and schema changed, so
every cached Claude reply was invalid and the 40-receipt eval was re-run live (40 calls). The
new fields are absent on most CORD receipts, and the eval metrics still score only the amount
fields, so the numbers stay comparable (README, `evals/report.md`).

## D21. Roles, approval limits and segregation of duties, without a login

**Need:** anyone could approve anything. The reviewer was a free-text name, so a clerk could
override a price mismatch on a 500M invoice.

| Option | Realism | Effort | Score |
|---|---|---|---|
| Real login (OIDC/SSO), roles from the identity provider | Production | High; needs an identity provider | Later |
| **Known users with roles and limits in settings; the API trusts the user id it is sent (chosen)** | Rules are real, identity is not | Low | **Best for a demo** |
| Keep the free-text name | None | None | Fails the scenario |

**Choice:** `INVOICEFLOW_USERS` (id=role) and `INVOICEFLOW_APPROVAL_LIMITS` (per role, in the base
currency; a role with no limit approves any amount). The rules:

- An unknown user gets 403.
- A clerk approves only up to the limit (default IDR 25M), and never an exception or a possible
  duplicate.
- A manager may override with a written reason, but not on an invoice whose data they
  corrected themselves (segregation of duties: the person who changes the numbers is not the
  one who signs off the exception).
- A clean, matched invoice above `INVOICEFLOW_AUTO_APPROVE_LIMIT` is not auto-approved. It waits
  as `pending_approval`.
- Foreign amounts are converted with a static table (`INVOICEFLOW_FX`), only for limits. A
  currency with no rate counts as above every limit.

The web UI has an "Acting as" switcher. **Tradeoffs:** anyone who can reach the API can claim
to be the manager. The rules are enforced, but who is asking is not proven. This is stated in
the README as the first thing to change before real use. In a one-manager team, segregation of
duties means that manager cannot fix and override the same invoice; the clerk has to make the
correction. That is deliberate.

## D22. Two reviewers on one invoice: optimistic locking

**Need:** the last write won silently. A clerk could save a correction from a screen opened
before the manager approved, and re-open an approved invoice without knowing it had changed.

| Option | Behaviour | Score |
|---|---|---|
| **Version number on the document; every write may send `expected_version`; SQLAlchemy `version_id_col` guards the commit (chosen)** | Stale screen → 409 "changed by someone else; reload". A true race → 409, not a lost update | **Best** |
| Claim/lock an invoice when opened | Locks left behind by closed tabs need expiry and admin release | Heavier |
| Last write wins | Silent data loss | No |

**Choice:** `Document.version` is bumped on every human action, including edits that touch only
child rows (`pipeline.touch`). The UI sends the version it shows and reloads on 409. **Tradeoff:**
API clients that do not send `expected_version` still get last-write-wins between requests,
though never a torn write inside one. Making it mandatory would break simple scripts; the UI
always sends it.

## D23. Tolerances: a share of the PO price; totals must add up to rounding

**Found:** (1) The price tolerance was 1% of the *larger* of the two prices, plus a flat 1.00 of
slack. So 40,401 against a PO price of 40,000 passed, and in SGD a 10.99 item could be invoiced
at 11.99. (2) "Adds up" allowed 1%, so on a 100M-rupiah invoice a 900k error was still lifted
to 0.95. On the 100 CORD receipts, clean arithmetic never drifts more than 0.03%, which is cash
rounding.

**Choice:** `money.within_tolerance`: a share of the PO price, where exactly the limit passes,
plus one minor unit of the currency (1 rupiah, 1 cent). `money.adds_up`: 0.1%, or the
currency's rounding slack (IDR 100, cent currencies 0.05), whichever is larger. **Tradeoff:**
one gold receipt whose lines really are 0.9% off its subtotal now goes to review, which is the
point. The Claude eval measures the effect on auto-acceptance (`evals/report.md`).

## D24. Credit notes: a separate path, booked as vendor credits

**Need:** a credit note looks like an invoice with small or negative amounts. Before, it went
through the 3-way match and could be auto-approved and exported as a bill to *pay*.

**Choice:** `document_type = credit_note` skips the PO match (match status `credit_note`) and is
routed to `exception`, so a human always decides. Negative printed amounts are stored as
positive credits, and approval within the user's limit is enough (no override, because nothing
disagrees). The export sends `type: vendor_credit`. **Deferred:** linking the credit note to
the invoice it reduces, and checking that it does not exceed it. The clerk does that by eye for
now; it needs an invoice-number reference field in the ERP payload and a rule per supplier.

## D25. Multi-page PDFs: pages stacked into one image

**Options:** per-page OCR with page numbers on every citation and a paged viewer; or render the
pages and stack them top to bottom into one tall PNG. **Choice:** stack them (pypdfium2, 150 dpi,
at most 10 pages and 40 megapixels). OCR, citations, grounding and the viewer then work
unchanged, and S8 (26 lines, total on page 2) reads end to end. **Tradeoff:** the viewer shows
one long scroll rather than pages, and text-layer PDFs are OCRed like scans. Using the text
layer would be faster and exact; that is a later optimisation.

## D26. Partial deliveries: count what was already billed; re-check when goods arrive

**Found:** the match compared each invoice with the goods receipt on its own, so two invoices
for 300 and 200 boxes each passed against 300 received. And an invoice held because goods had
not arrived stayed in the queue after the goods receipt came, until someone edited it.

**Choice:** each match row records its PO line. `invoiced_before()` adds up quantities on
approved and exported invoices for that PO line, and the check becomes `invoiced + already
billed <= received`. `POST /api/purchase-orders` (the ERP sync) re-matches every invoice still
waiting on a human whose PO changed, or that had no PO at all, so a late goods receipt releases
them by itself. Approved and exported invoices keep the match they were decided on.

## D27. Real sign-in: OIDC with Keycloak, and a Keycloak-compatible dev IdP without Docker

**Need:** D21 enforced roles but trusted the user id in the request body, so anyone who could
reach the API could approve as the finance manager. Invoices are financial records, and
approvals are the control an auditor checks first.

| Option | Proof of identity | Local setup | Production path | Score |
|---|---|---|---|---|
| **OIDC (Authorization Code + PKCE in the browser, JWT checked by the API); Keycloak in compose, a small Keycloak-compatible dev IdP without Docker (chosen)** | Signed token: signature (JWKS), issuer, audience, expiry | Keycloak container, or one `uvicorn` command | Point the issuer at the customer's Okta or Entra ID; map groups to the three roles | **Best** |
| Username and password stored in the app, session cookie | Yes | Simple | Every customer wants SSO; we would own password storage and resets | Weak |
| API keys per user | Yes | Simple | No SSO, keys get shared | Weak |
| Keep the trusted id, behind a VPN | No | None | Fails any audit | No |

**Choice.** Realm roles `clerk`, `ap_manager` and `admin`, in that order (each role can do what
the roles before it can). The API reads the person and their role **only** from the token
(`app/auth.py`). A `reviewer` field in a request body is ignored, so a body cannot name someone
else.

| Endpoint group | Who |
|---|---|
| Health, the public CORD sample list and sample images | Anyone (public data) |
| Everything else: documents, images, corrections, approvals, exports | Signed in, any role; approval rules as in D21 |
| ERP syncs (`POST /api/purchase-orders`, `POST /api/suppliers`) | `admin` |

The web app is a public client: it uses PKCE instead of a client secret and keeps tokens in
`sessionStorage`. Document images need the token too, so the page fetches them with it and shows
an object URL.

**Demo users** live in `deploy/keycloak/realm-invoiceflow.json`, with obviously fake passwords:
clara (clerk), mona and milan (ap_manager), adam (admin). A second manager exists so the
segregation-of-duties rule can be shown: the manager who corrected an invoice cannot sign off its
exception, but the other one can.

**No bypass.** Tests sign their own tokens with a throwaway key (`backend/tests/tokens.py`), so
pytest needs neither Docker nor an identity provider. Running without Docker uses `backend/devidp`,
which serves Keycloak's URLs from the same realm file. Scripts such as the scenario runner use a
second, dev-only client, `invoiceflow-cli`, with the password grant. That client exists only in
the local realm, and the web client does not allow the password grant.

**Tradeoffs.** Tokens in `sessionStorage` can be read by any script on the page, so an XSS bug
would expose them. Production would add a backend-for-frontend that keeps tokens server-side.
There are no refresh tokens: after 15 minutes the user signs in again, usually through a silent
redirect because Keycloak still has a session. The Keycloak container needs about 0.5–1 GB, so its
JVM heap is capped at 512 MB and the container at 1 GB.

## D28. Supplier master with aliases: the vendor on the invoice must be the PO's vendor

**Need:** an invoice from company A could be matched to company B's PO, and nothing compared the
names. Lines and prices can agree when two suppliers sell the same goods, and paying the wrong
company is a classic fraud path. But comparing raw names would flag "PT Kopi Gunung Mas"
against "Kopi Gunung Mas Coffee" every day.

| Option | Catches A-against-B | False alarms on name variants | Score |
|---|---|---|---|
| Exact string compare | Yes | Constant | No |
| Fuzzy similarity only | Partly (similar names of different companies pass) | Some | Weak |
| **Normalised name key + a supplier master with aliases, small OCR tolerance for unknown names (chosen)** | Yes | Only for names nobody has registered yet | **Best** |
| Match on tax id (NPWP, VAT number) | Best | None | Needs the tax id read from every invoice and a master that has it: the next step |

**Choice** (`app/suppliers.py`):
- **Name key.** Case, accents, punctuation, `&` and legal forms (PT, CV, Tbk, Pte, Ltd, Inc, LLC,
  GmbH, AG, S.A., W.L.L. and others) are dropped, and the remaining words are joined without
  spaces. So "PT. Kopi Gunung Mas Tbk" and "kopi gunung mas" give the same key, and so does an
  OCR read that lost a space ("PT DapurLengkap").
- **Supplier master.** `POST /api/suppliers` (admin; the ERP sync) stores each supplier with its
  aliases. A name that resolves to the PO vendor's entry is `same` or `alias`. A name that
  resolves to another entry is a `mismatch`.
- **Names not in the master** are compared by key, allowing one or two characters of OCR noise
  (similarity ratio ≥ 0.9). Anything else is a `mismatch`.

A mismatch makes the match an **exception**, with the reason "invoice is from X but PO-… is with
Y", so only a manager can override it. A supplier sync re-checks waiting invoices, so adding an
alias releases an invoice that was held only because of its name. The duplicate check uses the
same master, so two aliases count as one supplier there too.

**Tradeoffs.** A supplier missing from the master, with a trading name unlike its legal name,
is held until someone adds the alias. That is the safe direction. The 0.9 noise ratio is a
judgement call, not a measured number; tax ids would remove the need for it.

## D29. Three-decimal currencies: dinars are priced in fils

**Found:** KWD, BHD, OMR, JOD and TND (and LYD) have 1000 minor units. The code treated them
like cent currencies, which caused three bugs:
1. `parse_amount("KWD 1.250")` read **1,250** dinars. The rule "a separator followed by three
   digits groups thousands" is right for rupiah and wrong here: a 1000× error.
2. `fmt()` rounded every amount to two decimals, so 1.255 became 1.25 or 1.26.
3. The tolerances used one cent instead of one fils.

**Options:** a full money library with per-locale parsing (Babel, py-moneyed), or **a small table
of decimals per currency, with the parser and formatter taking the currency (chosen)**. The
invoices carry an ISO code or a symbol, so knowing the currency is the hard part, and that is
already solved; a library would add weight for little gain.

**Choice.** `money.decimals()` gives 0 for IDR, JPY, KRW and VND, 3 for the dinar group, and 2
for everything else.
- In a three-decimal currency, a lone separator, or a last separator that differs from the ones
  before it, is the decimal point even with three digits after it. So "1,250.500" and "1.250,500"
  are both 1250.5.
- Values are stored rounded to the currency's decimals.
- The minor unit is 0.001 and the rounding slack is 0.005.
- The web app keeps each currency's ISO decimals (KWD 1.255).

**Tradeoff.** "KWD 12,500" is ambiguous on paper. It is read as 12.5, because dinar invoices
rarely group thousands without decimals, and the arithmetic check flags the invoice if that
reading is wrong.
