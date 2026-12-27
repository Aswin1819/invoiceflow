# 1. What problem this solves, and for whom

## The person

Think of an accounts-payable (AP) lead at a mid-size distributor. Her team receives thousands
of supplier invoices and receipts a month, as photos and scans, in hundreds of layouts. For each
one, a clerk types the numbers into the accounting system. Then they check the invoice against
two other records:

- the **purchase order (PO)**: what the company agreed to buy, at what price;
- the **goods receipt (GR)**: what actually arrived at the warehouse.

Checking all three against each other is called a **3-way match**. Only when they agree should
the invoice be paid.

## The pain

- Typing and checking takes minutes per invoice. Multiply by thousands.
- Template-based capture tools break every time a vendor changes its layout.
- The costly mistakes are the ones nobody sees: a misread total that gets paid, the same invoice
  paid twice, or a supplier quietly charging more than the PO says.

## What InvoiceFlow+ does

1. Reads a receipt image and extracts the amounts and line items with Claude.
2. Links every value to the exact place on the page it came from (a **citation**).
3. Works out how much to trust each value, using checks we can verify ourselves.
4. Catches duplicates.
5. Runs the 3-way match against POs and goods receipts.
6. Sends anything doubtful to a human review queue, with the reason.
7. Logs every correction and approval.
8. Exports approved invoices to an accounting system, exactly once.

## The one number that matters

Raw extraction accuracy is not what a finance team buys. They buy this:

> **How many invoices can skip a human, while wrong values among those stay near zero?**

The project reports this as two numbers side by side: the **auto-accept rate** and the **error
rate among auto-accepted values**. Keep both in mind while reading. Most design choices exist to
push the first up without letting the second rise.

# 2. The big picture

![Architecture: browser, FastAPI backend modules, database, data files, Claude API, mock ERP](diagrams/01-architecture.png)

There are three running parts:

- **Web app** (Next.js, port 3101). Screens for the dashboard, adding invoices, the review
  queue, one document, and exports. It only talks to the API.
- **Backend** (FastAPI, port 8101). All the logic. `main.py` is a thin layer of HTTP routes; the
  real work is in `pipeline.py` and the modules it calls.
- **Database**. SQLite by default, so it runs with nothing installed. Postgres (port 5501) under
  Docker Compose. The same code runs on both.

Two kinds of data sit on disk:

- **Real receipts** from the public CORD-v2 dataset, with their OCR words and labels.
- **Derived purchase orders**, generated from those receipts. They are not real; section 3
  explains why and how.

Claude is reached through your own Claude Code login by default (the `claude` CLI), or through
the API when a key is set. Without either, a fake client stands in, so the whole system still
runs, and the tests and evals run offline.

## The repository at a glance

| Path | What is there |
|---|---|
| `backend/app/` | The application code |
| `backend/tests/` | 90 tests and three committed real receipts |
| `web/` | The Next.js frontend |
| `scripts/` | Fetch the dataset, derive POs, copy test fixtures, draw and run the AP scenarios |
| `scenarios/` | The eight scenario invoices, their POs, and the last real run's results |
| `evals/` | Evaluation runner, report, CI gate files, promptfoo suite |
| `docs/API.md` | The HTTP contract between web and backend |
| `docs/scenarios.md`, `docs/edge-cases.md` | The real-world scenarios and the edge-case table |
| `DECISIONS.md` | Every significant choice, with the options scored |

# 3. How data flows end to end

## From the internet to the database

![Data pipeline: Hugging Face to fetch script to images and docs, then derived POs, seed, app, evals and fixtures](diagrams/02-data-pipeline.png)

**Step 1. Fetch the real receipts.** `scripts/fetch_data.py` downloads the CORD-v2 test split
(100 receipts, licence CC-BY-4.0) from Hugging Face. For each receipt it writes:

- a PNG image in `data/raw/cord/images/`;
- a JSON file in `data/raw/cord/docs/` with every OCR word, its bounding box, its printed line,
  and the ground-truth answer (`gt_parse`).

CORD also labels each OCR word with its meaning (for example `total.total_price`). That label is
the answer. We keep it in the file but strip it before any model or the baseline sees the text.
A test (`test_prompt_never_contains_ground_truth_labels`) guards this.

**Step 2. Derive purchase orders.** Public receipt datasets have no POs. So
`scripts/derive_pos.py` builds one PO and one goods receipt per receipt, from its true line
items. It is deterministic: the random generator is seeded by the receipt's id, so every run
gives the same file. About 30% get one injected problem:

| Scenario | Share | What changes |
|---|---|---|
| clean | 70% | PO and goods receipt agree with the receipt |
| price_mismatch | 10% | PO unit price of one line is 10% lower |
| short_receipt | 10% | one line received one unit less (or none) |
| not_on_po | 5% | one receipt line is missing from the PO |
| no_po | 5% | no PO exists at all |

Because we know what we injected, we can measure whether the match logic catches it.

**Step 3. Seed.** When the API starts, `app/seed.py` loads the POs into the database. The
`no_po` cases are skipped on purpose; those invoices must arrive with no PO.

## One invoice, start to finish

![Sequence of one upload: clerk, web, API, pipeline, OCR, LLM, validation, database](diagrams/03-ingest-sequence.png)

This is `pipeline.ingest()`, step by step:

1. **Store.** Hash the file (SHA-256) and save it under `data/uploads/`.
2. **OCR.** Look the hash up among the CORD images. A match returns the real OCR tokens. Each
   token gets an integer id. No match means no OCR (see section 9).
3. **Extract.** Send the tokens (and the image) to the LLM client. It returns JSON: a value, a
   confidence and the cited token ids for each field and line.
4. **Validate.** Turn the model's confidence into one we can trust (section 4).
5. **Duplicate check.** Same file hash, or the same total and line amounts as an earlier invoice.
6. **Match.** Find the PO and run the 3-way match.
7. **Route.** Pick a status (below).
8. **Save** everything, including an event for each step (the audit trail).

## Where a document ends up

![Routing decision: duplicate, then needs_review, then exception, then approved](diagrams/04-routing.png)

The order of these questions is deliberate:

- **Duplicate first.** Paying twice is the one unforgivable AP error.
- **Data before business.** A low-confidence field may be the *reason* the match failed. Calling
  it a supplier problem before the numbers are trusted would send clerks chasing vendors over a
  misread digit.
- **Approved** means nobody had to touch it. This is called straight-through processing (STP).
  The `approved_by` column says `auto`. If a reviewer later edits or rejects the invoice, that
  mark is cleared, so the STP rate on the dashboard counts only invoices nobody touched.

# 4. Each component, and why it is built that way

## OCR: `ocr.py`

A document is a list of **tokens**: text, a box `(x0, y0, x1, y1)` in image pixels, and a line
number. `region(token_ids)` returns the union box and text of some tokens. That is all a
citation is.

*Why use the dataset's OCR instead of an OCR engine?* CORD ships human-verified OCR with boxes.
Using it keeps the evaluation about extraction, not about which OCR engine was installed, and it
needs no native binaries on Windows. `OcrProvider` is a small interface; a production system
would plug Textract or Azure Document Intelligence in here.

*And for every other document?* A supplier invoice is not in CORD, so `OcrService` falls back to
**RapidOCR**, a local engine that installs with pip. It returns one box per piece of text, and
`group_lines()` puts boxes at the same height into one printed line. On a tilted phone photo
"the same height" is wrong: the item name on the left sits higher than its amount on the right.
So the code measures the tilt from the engine's rotated boxes and straightens the rows first
(section 8, S6, shows the bug this fixed). PDFs are rendered page by page and stacked into one
tall image, so the same code handles them.

## The prompt and the schema: `extraction/prompt.py`, `extraction/schema.py`

The model sees one printed line per row, each token tagged with its id:

```
[0]Ash [1]Chick [2]Sambal [3]Matah [4]5 [5]75.000
[6]Jamur [7]Goreng [8]2 [9]10.000
[10]Subtotal [11]85.000
[12]Pajak [13](10%) [14]8.500
[15]Total [16]93.500
```

It must return a fixed JSON shape: `subtotal`, `tax`, `service_charge`, `discount`, `total`
(each with `value`, `confidence`, `source_token_ids`), and `line_items`. The schema is written by
hand so you can read exactly what Claude receives. It is sent as a structured-output constraint
(`output_config.format`), and every reply is validated again with Pydantic.

*Why cite token ids, not coordinates?* Models are poor at pixel coordinates but good at pointing
at text they read. Ids are exact, cheap, and checkable: we can confirm the cited text contains
the value.

## The LLM clients: `extraction/llm.py`

One small interface, four implementations. `LLM_PROVIDER` picks one:

| Client | Used for | What it does |
|---|---|---|
| `ClaudeCodeClient` | local runs (default) | Runs `claude -p` headless on your Claude Code login: one turn, no tools, OCR text on stdin, JSON checked with Pydantic, one retry |
| `AnthropicClient` | production, later | Calls `claude-sonnet-5-6` through the API with the schema, effort `low`, image + tokens |
| `FakeLLMClient` | tests, offline runs | Returns the regex baseline's answer, labelled with 0.9 confidence |
| `ReplayClient` | evals, CI | Caches each real reply on disk, keyed by a hash of everything that could change it |

*Why the Claude Code CLI first?* There was no API key yet, and the user already has a Claude
subscription. The CLI uses that login, so real Claude runs locally with no new account and no
per-token bill. Its environment has `ANTHROPIC_API_KEY` removed, so it can never bill a key by
accident. The cost: it sends text only (no image), and JSON is requested in the prompt rather than
enforced, which is why the reply is validated and retried once.

*Fail safe.* Any problem (API error, expired login, refusal, cut-off reply, schema failure, bad JSON) becomes an
`ExtractionError`. The pipeline still creates the document, with every field flagged for review.
Nothing is lost and nothing is silently approved.

## Calibrated confidence: `extraction/validate.py`

This is the most important file for the product. A model will say "0.95" for a value it misread.
So we check its work.

![Step 1, grounding: each failed check caps the value's confidence](diagrams/05a-grounding.png)

**Grounding** (per value): is it a number, did it cite tokens, do those tokens contain the
digits? Each failure caps confidence and adds a reason.

![Step 2, arithmetic and threshold: caps or lifts, then anything below 0.85 goes to review](diagrams/05b-arithmetic.png)

**Arithmetic** (across values, in `reconcile()`):

- line amounts should add up to the subtotal;
- with no subtotal, lines plus tax and service, minus discount, should explain the total;
- subtotal + tax + service − discount should equal the total (or subtotal = total, for
  tax-inclusive receipts).

A failed check caps the fields involved at 0.7. A passed check lifts them to at least 0.95,
because arithmetic is independent evidence. Lines with nothing to check against are capped at
0.8, and so is a line with a zero or missing amount even when the sum matches: it adds nothing
to the sum, so the sum is no evidence for it. A lift never applies to a value that failed
grounding.

Anything below **0.85** needs review, except discount, which needs **0.95**. Thresholds are per
field (`INVOICEFLOW_FIELD_THRESHOLDS`, for example `discount=0.95,line=0.9`). Every reason is shown to the reviewer, so they know *why*
a field is in their queue.

*After a human edit*, `pipeline.revalidate()` re-runs the arithmetic on the current values.
Human-corrected values are **locked**: they count in the sums but are never flagged again. This
is why `validate.py` stores the grounding result separately (`grounded_confidence`,
`grounded_reasons` columns): the arithmetic can be redone from a clean slate.

## The 3-way match: `matching.py`


![Finding the PO: typed PO number wins, otherwise best similarity score](diagrams/06a-find-po.png)

**Finding the PO.** If the uploader typed a PO number, we use it. If the invoice prints one that
exists, we use that. Otherwise (receipts carry none) every PO is scored by how well its line names overlap the invoice's (word-level Jaccard, ignoring
units and spaces lost in OCR, so "Takeawaybox750ml" equals "Takeaway box 750 ml"), in both
directions. A line's score is halved when its unit price differs by more than 5%: two
shops often sell an "Iced Tea", and the price is what tells them apart. The best score becomes
the confidence of the `po_number` field, so a shaky auto-match goes to review like any other
doubtful value.

![Checking each invoice line against the PO and the goods receipt](diagrams/06b-check-lines.png)

**Checking lines.** Each invoice line must match a PO line. Its unit price must be within 1% of
the PO price (exactly 1% passes). Its quantity, plus what earlier approved invoices already
billed on that PO line, must not exceed what was received. The invoice currency must be the
PO's currency. Goods-receipt lines are paired with PO lines **by
position**, not by name, because one PO can list the same item twice. An invoice with no line
items cannot pass: there is nothing to compare, so it goes to a human.

## Review and corrections: `pipeline.py`

![Review loop: edit, revalidate, rematch, route; approval checks the version and the role; export](diagrams/07-review.png)

- Every edit writes a row to `corrections` (old value, new value, old confidence, reviewer).
  That table is the raw material for calibrating thresholds later.
- Editing an approved (not yet exported) invoice re-opens it.
- Approving an invoice whose match failed, or a possible duplicate, returns HTTP 409 unless an
  `override_reason` is given. The reason is stored in the audit trail.
- **Who may approve.** The user and their role come from the signed-in token (section 9): a
  clerk, a finance manager (`ap_manager`) or an admin. A clerk approves clean invoices up to IDR 25M. Only a manager
  overrides an exception or a duplicate, and never on an invoice they corrected themselves
  (segregation of duties: the person who changes the numbers does not also sign off the
  exception). Clean invoices above the auto-approve limit wait as `pending_approval`.
- **Two people at once.** Every human action bumps the document's `version`. The web app sends
  the version it is showing; if someone else changed the invoice meanwhile, the API answers 409
  and the page reloads. Nothing is silently overwritten.
- Exported and rejected documents cannot be edited.

## Export: `erp.py`

`MockErp` pretends to be NetSuite or Xero. It has its own table and assigns its own bill ids.
Each bill (or vendor credit, for a credit note) is sent with the idempotency key `invoiceflow-<document id>`. If an export crashes
halfway and is re-run, the ERP returns the existing bill instead of booking a second payable.
This is the property that keeps finance teams trusting automation.

## Money parsing: `money.py`

"25.000" is twenty-five thousand in Indonesia and twenty-five in the US. The parser treats a
separator followed by exactly three digits as a thousands separator. It also handles "Rp. 91,000",
"(0)", "-60.000" and "25,000.50". Small file, but many real AP bugs live in exactly this place.

## Storage: `models.py`

One row per extracted field and per line item, not a JSON blob on the document. That makes
questions like "which field do reviewers correct most?" a one-line SQL query. Only portable
column types are used, so SQLite and Postgres behave the same.

## The web app: `web/`

Client components fetch from the API. The document page is the core screen: the receipt image on
the left with a coloured box for every cited value (green ≥ 0.9, amber 0.7–0.9, red below 0.7),
and on the right the fields, line items, match panel, timeline and LLM usage. Boxes are
positioned as percentages of the image size, so they scale with it. Hovering a row lights up its
box, and the other way round.

The look comes from a small design system in `web/app/globals.css`, in three layers.
**Primitives** are raw colours from Tailwind's OKLCH palette (slate, emerald, green, amber, red,
blue). **Semantic** tokens say what a colour is for (`--primary`, `--muted-foreground`,
`--danger-soft`); dark mode swaps only this layer. **Component** tokens hold sizes and timing
shared by one kind of component (`--control-height`, `--card-padding`, `--duration-fast`).
Components use only the last two, never a palette colour or a hex value. On top of that sit
shadcn-style components built on Radix primitives and the Inter font, with tabular figures so
amounts line up digit for digit. Every page has a loading skeleton, an empty state that says what
to do next, and an error banner with a retry. Contrast was computed from the OKLCH values: every
text pair is 4.5:1 or better, and focus rings and form-field borders 3:1 or better (WCAG 1.4.11),
in both themes. Motion stops when the OS asks for reduced motion.

# 5. Key decisions and tradeoffs

The full reasoning is in `DECISIONS.md`. The short version:

| Decision | Chosen | Main reason | Cost of the choice |
|---|---|---|---|
| Dataset | CORD-v2 test | Line items + word boxes, open licence | No vendor or date fields |
| OCR | Dataset OCR, then local RapidOCR | Clean eval; any invoice still gets citations | ~100 MB of dependencies, CPU time |
| Citations | Model cites token ids | Exact and checkable | Needs OCR tokens |
| Confidence | Self-report + checks | Explainable, independent evidence | Hand-tuned caps |
| Output format | JSON schema (structured outputs) | Readable contract, validated | — |
| Model | Sonnet 5.6, effort low, image + text | Reading task; half Opus's price | Effort level unverified |
| Fake client | Baseline in disguise | Real data through real checks, offline | Says nothing about Claude |
| Routing order | Duplicate → review → exception | Fix data before blaming suppliers | — |
| PO lookup | Jaccard + price | Explainable, fixed real failures | Same name + price is ambiguous |
| Derived POs | Seeded, injected scenarios | Gives match logic a real score | Not real supplier data |
| Roles | Realm roles in signed OIDC tokens | Identity is proven; works with Okta or Entra ID | Keycloak container to run locally |
| Two reviewers | Version number, 409 on a stale save | No locks to clean up | Clients that skip the version get last-write-wins |
| Credit notes | Own path, always a human, vendor credit | Never paid by mistake | Not yet linked to the invoice it reduces |
| Storage | Rows; SQLite or Postgres | Queryable corrections | — |
| Export | Idempotency key per document | Never double-book | — |
| Evals | Own runner + promptfoo | Corpus metrics + per-case view | Two tools to know |

## Three tradeoffs worth understanding deeply

**Threshold vs. risk.** Lower the review threshold and more invoices go straight through, but
more wrong values slip in. The offline eval shows this cleanly. The baseline and the fake client
extract *identical* values. The fake simply claims 0.9 confidence instead of 0.6. Result: 79% of
values auto-accepted instead of 32%, at a 5.4% error rate instead of 3.7%. Same data, different
trust, different risk.

**Checks earn their keep.** Two line-item rules (check lines against the total when no subtotal
is printed; flag lines with nothing to check against) cut errors among auto-accepted values from
10.7% to 5.5% in the offline run, and the zero-amount line rule and the discount threshold
took it to 5.4% (on real Claude replies, from 6.0% to 2.6%). Removing only the second rule
brings the offline rate back to 8.8%.

**Simple matching first.** Word overlap plus a price check is easy to explain to a finance
controller. Embeddings would handle "Teh Manis" vs "Sweet Tea", but would be harder to debug and
explain. At this size, simple wins.

# 6. How to run, test and evaluate it

## Run it locally (no Docker)

```
git clone https://github.com/Aswin1819/invoiceflow.git
cd invoiceflow
python -m venv .venv
.venv\Scripts\pip install -r backend\requirements.txt
.venv\Scripts\python scripts\fetch_data.py        # about 220 MB, once
.venv\Scripts\python scripts\derive_pos.py
.venv\Scripts\python -m uvicorn devidp.app:app --app-dir backend --port 8301   # sign-in
.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --port 8101
```

The first server is the dev identity provider: it plays Keycloak from the same realm file.
In another terminal:

```
cd web
npm install
npm run dev
```

Open `http://localhost:3101`, sign in as `clara` / `clara-dev-pw` (or mona, milan, adam), go
to **Add invoices**, and click **Process** on a receipt.

`GET http://localhost:8101/api/health` tells you which LLM is active. With the Claude Code CLI
installed and logged in (`claude auth login`), the default is `"claude_code"`. Force one with
`LLM_PROVIDER=claude_code`, `anthropic` (needs `ANTHROPIC_API_KEY`) or `fake`.

## Run it with Docker

```
docker compose up --build
```

This starts Postgres on 5501, Keycloak on 8301, the API on 8101 and the web app on 3101. It mounts `./data`, so
fetch the data on the host first. The web container waits until the API's health check passes.
This was verified end to end: all services healthy, a browser sign-in through Keycloak, a
receipt ingested and shown with its image, and sign-out. There is no Claude Code CLI inside the container, so it uses an API key if set, else
the fake. `docker compose down` stops it.

## Test it

```
cd backend
..\.venv\Scripts\python -m pytest
```

90 tests, all offline. They use three real CORD receipts committed under
`backend/tests/fixtures/`. A helper, `oracle_reply()`, builds a *perfect* model reply from the
labels; most API tests start from it and break one thing (a misread total, a missing citation, a
wrong line amount) to check the system reacts correctly.

To run the same tests on Postgres, set `INVOICEFLOW_TEST_DATABASE_URL`. CI does this. CI also
runs ruff (Python lint and format) and ESLint plus Prettier on the web code.

## Evaluate it

```
.venv\Scripts\python evals\run_eval.py                  # baseline vs LLM
.venv\Scripts\python evals\run_eval.py --llm anthropic  # live Claude, replies cached
.venv\Scripts\python evals\run_eval.py --llm replay     # re-score the cache, no API calls
```

![Eval flow: receipts through baseline and LLM, same validation, scored, CI gate](diagrams/08-eval.png)

The runner scores both systems through the *same* validation code, writes `evals/report.md` and
raw results to `evals/results/`. With `--gate evals/gate.json` it exits with code 1 if a metric
crosses its limit. CI runs it on every push.

**promptfoo** gives a second view: one row per receipt, one column per assertion (total right,
all header fields right, line amounts right, every value cited). It calls the real extractor
through `evals/promptfoo/provider.py`.

# 7. Eval results, explained

Two runs. **Real Claude**: `claude-opus-5-5` through the Claude Code CLI on the user's
subscription, OCR text only, effort `low`, on the first 40 test receipts (40 calls, 0 errors),
re-recorded on 2026-12-26 after the prompt gained supplier, number, date, currency and PO number.
**Offline**: the fake client on all 100 receipts. The fake is the regex baseline wearing an LLM's
confidence, so its column shows the pipeline, not Claude.

| Metric | Baseline (40) | **Real Claude (40)** | Baseline (100) | Fake client (100) |
|---|---|---|---|---|
| Header field accuracy, printed fields | 80.0% | **98.9%** | 80.8% | 80.8% |
| Header field accuracy, incl. correctly absent | 90.0% | 96.5% | 91.2% | 91.2% |
| Line-item F1 | 79.6% | **89.8%** | 80.4% | 80.4% |
| Docs fully correct | 42.5% | 65.0% | 40.0% | 40.0% |
| Auto-accepted values | 34.1% | **87.7%** | 32.0% | 79.2% |
| Errors among auto-accepted values | 6.8% | **3.0%** | 3.7% | 5.4% |
| 3-way match accuracy | 56.4% | **84.6%** | 59.6% | 59.6% |
| 3-way match accuracy on gold lines | 94.9% | 94.9% | 96.0% | 96.0% |

How to read each line:

- **Header field accuracy.** Exact match after normalising numbers. "Printed fields" only counts
  fields the receipt shows; it is the honest number. Including correctly-absent fields inflates
  it, because most receipts have no discount, and saying "none" is easy.
- **Line-item F1.** A predicted line counts as right when its amount equals a true line's amount
  and the names share a word. F1 balances missed lines and invented ones.
- **Docs fully correct.** Every field and every line right. A strict number: about 40% for
  regex, 65% for Claude.
- **Auto-accepted and errors among them.** The pair from section 1. Claude lets 88% of values
  through with no human, against 34% for regex, and only 3.0% of them are wrong (regex: 6.8%).
  The first scoring was 92% through with 6.0% wrong. Most of those errors were zero-amount
  modifier lines (a sauce under a priced item) that the sum check had lifted to 0.95, though a
  zero adds nothing to a sum. Capping such lines, and a stricter 0.95 threshold for discount,
  traded 5 points of automation for less than half the errors (2.6%), measured on the same
  cached replies. Re-recording the replies with the longer prompt gave 3.0%: 8 wrong values
  instead of 7, within the noise of two runs on 40 receipts. Of the 8, one was read correctly but is missing from the CORD
  labels (a TOTAL that CORD files under another key).
- **The fake column.** It differs from the baseline only because the fake claims higher
  confidence: same values, more of them auto-accepted, more errors slip through.
- **Match accuracy on gold lines (96%).** The matcher run on the *true* lines. This isolates the
  matcher: the remaining 4% are genuinely ambiguous cases (two receipts with the same items at
  the same price).
- **Match accuracy on extracted lines.** Regex lines: 56–60%. Claude's lines: 85%. The gap to
  the gold-line score is caused by extraction errors, and Claude closes most of it.

**Per field**, the baseline is weakest on discounts (1 of 4 right in the 40). Discount lines are
printed in many styles: "-60.000", "(0)", "Disc". Claude got all 4, and every total.

**Cost and latency.** The run used the subscription, so there is no per-call dollar figure:
about 3,300 input and 570 output tokens per receipt, which at Sonnet 5.6 API prices would be
roughly $0.012. Latency was 10 s at p50 and 12 s at p95. Most of that is the CLI starting up,
so do not read it as API latency.

**CI.** The 40 replies are cached in `evals/cache/`. CI re-scores them (`--llm replay --limit 40`)
against `evals/gate.claude.json`, whose floors sit just under these numbers: no calls, no cost.

# 8. Real-world scenarios

The eval in section 7 uses shop receipts. A real accounts-payable (AP) team sees something
else: supplier invoices, credit notes, foreign currency, phone photos, PDFs, and two people
working one queue. This chapter plays one month end of an invented company through the real
system, with real Claude, and shows what happens in each case.

**The company.** Nusa Rasa Group runs restaurants in Jakarta and one in Singapore. Its books are
in rupiah (IDR). Two people work the AP queue:

| Person | Does | May approve |
|---|---|---|
| AP clerk | Uploads, fixes misread values, approves clean invoices, rejects bad ones | Up to IDR 25 million. Never an exception or a possible duplicate. |
| Finance manager | Signs off big invoices and exceptions | Any amount. Exceptions with a written reason, but not on an invoice they edited. |

**How it was run.** `scripts/make_scenarios.py` draws the invoices (suppliers, POs and numbers are
all invented). `scripts/run_scenarios.py` plays every step through the same HTTP API the web app
uses, as the clerk or the manager. The purchase orders and goods receipts arrive the way an ERP
would send them: `POST /api/purchase-orders`.

**Result of the last run: 24 of 24 steps behaved as a real AP team would expect.** The table below tells each story in one line. The
diagrams that follow show how each case flows.

| # | What happens in real life | What InvoiceFlow+ did |
|---|---|---|
| S1 | A perfect invoice: matches the PO and the delivery | Approved with nobody touching it |
| S2 | The supplier charged 6.9% more for chicken | Exception naming the line; clerk blocked; manager approved with a reason |
| S3 | Only 300 of 500 boxes arrived, but all 500 were billed | Held; corrected invoice approved; the rest held until the boxes arrived, then released by itself |
| S4 | The same bill sent again with a new number | Held as a duplicate. Another supplier's invoice with the same number was not held |
| S5 | A Singapore-dollar invoice worth IDR 58.9M | Waited for the manager; clerk refused; a stale save got "reload" |
| S6 | A blurry, tilted phone photo | Doubtful values flagged with reasons; after the clerk's fixes, approved |
| S7 | A credit note | Never paid; exported as a vendor credit |
| S8 | A 2-page PDF with no PO number | Both pages read; PO found from the lines; approved |

## S1. A perfect invoice pays itself

![S1: a clean invoice is read, checked, matched and approved with no human](diagrams/09-s1-clean.png)

This is the case that pays for the product. Three independent checks agree: the arithmetic on
the page, the PO, and the goods receipt. The amount is under the auto-approve limit, so no one
needs to look. If any check had failed, the invoice would have stopped.

## S2. The supplier charged more than agreed

![S2: a price above tolerance goes to the manager, not the clerk](diagrams/10-s2-price.png)

Two details matter. First, the tolerance is 1% **of the PO price**, and exactly 1% passes. The
shallots at 40,400 against 40,000 go through; 40,401 would not. Before this pass, the rule
measured against the larger of the two prices and added a flat 1.00, so it let small overcharges
slip. Second, approving a price exception is a **manager** decision, so the clerk's attempt is
refused with a clear message.

## S3. Only part of the order arrived

![S3: partial delivery, a corrected invoice, and a late goods receipt](diagrams/11-s3-partial.png)

This scenario found two bugs. **Bug 1:** each invoice was compared with the goods receipt on its
own, so two invoices for 300 and 200 boxes both passed against 300 received. Now the match adds
up what earlier approved invoices already billed on that PO line. **Bug 2:** when the rest of the
boxes arrived, the held invoice stayed in the queue until someone edited it. Now the ERP sync
re-checks waiting invoices, and this one approves itself. A third problem showed up only with
real OCR: "Takeawaybox750ml" (spaces lost) did not match "Takeaway box 750 ml" on the PO. Names
are now compared with spaces, units and punctuation ignored, but product codes such as
"HPL754DR" are kept whole.

## S4. The same bill, twice

![S4: duplicate rules, strongest evidence first](diagrams/12-s4-duplicate.png)

A real AP team identifies a bill by **supplier + invoice number**. Before this pass the system
did not read either, so it could only compare amounts. That held innocent suppliers who share a
price list, and it could not tell "same number, different supplier" from a real re-send. Now
there are three rules, strongest first, and the reason on the screen names both invoice numbers.

## S5. A foreign-currency invoice above the clerk's limit

![S5: approval limits in the base currency, and a stale save refused](diagrams/13-s5-fx-limit.png)

The invoice is checked in **its own** currency (SGD, to the cent) but the limit is in **rupiah**,
converted with a configured rate. The last two messages show optimistic locking: every human
action bumps a version number. A save from a screen opened before the manager's approval carries
the old number, so it is refused instead of silently undoing the approval.

## S6. A phone photo of a crumpled invoice

![S6: a photo flows through OCR, checks and the match, so a misread is caught twice](diagrams/14-s6-photo.png)

**This is the scenario that found the most interesting bug.** On the tilted photo, OCR put each
item name next to the amount of the row below ("Carrots ... 240,000" instead of 480,000). Claude
followed the OCR rows. Every line still multiplied out and the lines still added up to the
subtotal, so the arithmetic check could not see the problem. The 3-way match did: every price
disagreed with the PO, so the invoice became an exception and nothing wrong would be paid. The
fix is in the OCR step: the OCR engine returns rotated boxes, so the code measures the page tilt
and straightens the rows before grouping words into lines. The lesson: **arithmetic proves that
numbers are consistent, not that they belong to the right item.** That is why the PO match is a
separate, independent check.

## S7. A credit note

![S7: credit notes never go through the PO match and export as vendor credits](diagrams/15-s7-credit.png)

Before this pass, a credit note looked like a small invoice: it could match a PO, be
auto-approved and be exported as a bill to **pay**. Now Claude reads the document type, and a
credit note takes its own path. It always goes to a human, and the ERP receives a `vendor_credit`.

## S8. A two-page PDF with no PO number

![S8: PDF pages stacked into one image; the PO found from the lines](diagrams/16-s8-pdf.png)

Stacking the pages into one tall image is a deliberate shortcut. OCR, citations and the viewer
all work unchanged, and the total on page 2 is still cited with a box. The PO is found the same
way as for any receipt without a PO number: by item names and prices.

## Edge cases, in plain English

The full table, with test names, is in `docs/edge-cases.md`. In short:

| Situation | What happens now | Changed in this pass? |
|---|---|---|
| Same file uploaded twice | Held as a duplicate | No, already right |
| Same bill, new invoice number | Held; reason names both numbers | Yes |
| Same number from a different supplier | Not held; noted | Yes |
| Same amounts from two suppliers | Not held | Yes (was held) |
| Total off by 0.9% | Flagged (only rounding is forgiven now) | Yes (1% was forgiven) |
| Tax printed as "exempt" | Read as 0, not flagged | Yes |
| Price exactly 1% over the PO | Passes; one rupiah more fails | Yes |
| Two part-invoices billing more than arrived | Second one held | Yes |
| Goods arrive after the invoice | Invoice released by itself | Yes |
| Invoice currency differs from the PO | Exception | Yes |
| No PO number printed | PO found from the lines | No, already right |
| PO number printed but unknown | Flagged; never silently swapped | Yes |
| Phone photo, tilted | Rows straightened; doubtful values flagged | Yes |
| PDF, several pages | Read as one document (up to 10 pages) | Yes (PDFs were refused) |
| Not an invoice at all | Sent to a human | Yes (could be approved) |
| Not an image or PDF; over 15 MB; over 40 megapixels | Refused (415 / 413) | Partly (pixel limit is new) |
| Claude times out or returns broken JSON | Retried once, then sent to a human | No, already right |
| Clean invoice above IDR 25M | Waits for a manager | Yes |
| Clerk approves above limit, or overrides | Refused, with the reason | Yes |
| Manager overrides their own edit | Refused (segregation of duties) | Yes |
| Two people edit the same invoice | The late save gets "reload" | Yes |
| Real login (SSO) | OIDC sign-in; the API checks every token (section 9) | Yes, after the pass |
| Vendor name vs PO vendor | Flagged unless the names are the same supplier or a known alias | Yes, after the pass |
| Kuwaiti dinar and other 3-decimal currencies | Read with their fils, not 1000× too high | Yes, after the pass |

## Before and after, in numbers

| Measure | Before this pass | After |
|---|---|---|
| Scenario steps that behaved as a real AP team expects | 0 of 24 (no invoice outside the dataset could be read) | 24 of 24 (after four bugs found in three earlier runs) |
| Tests | 59 | 90 |
| Real-Claude eval (40 receipts): auto-accepted / wrong among them | 87.3% / 2.6% | 87.7% / 3.0% |
| Real-Claude eval: 3-way match accuracy | 82.0% | 84.6% |

The eval was re-recorded because the prompt changed (it now asks for supplier, number, date,
currency and PO number). One more value out of about 270 was wrong in the new replies. That is
within the noise of two runs of the same model on 40 receipts, and it is still under the 3% CI
ceiling, but it sits right at it.

# 9. Closing the gaps: real sign-in, suppliers and dinars

The scenario pass left three items open. All three are closed now, each with tests.

## Real sign-in

Before, the API believed whatever user name a request carried. Anyone who could reach it could
approve as the finance manager. Now everyone signs in through an **identity provider**: Keycloak
in docker compose, and the customer's Okta or Entra ID in production. The API checks a signed
token on every request.

![Sign-in: Authorization Code with PKCE, then every API call carries the signed token](diagrams/17-sign-in.png)

Four things in that diagram are worth knowing for an interview:

- **PKCE instead of a secret.** Code running in a browser cannot keep a secret. So the web app
  makes a random *verifier*, sends only its hash at the start, and shows the verifier itself when
  it trades the one-time code for a token. Someone who steals the code cannot use it without the
  verifier, which never left the tab.
- **`state` stops a forged sign-in.** It is a random value the web app checks when the browser
  comes back, so an attacker cannot make you finish a sign-in they started.
- **The API trusts only the signature.** It fetches the identity provider's public keys once
  (JWKS). It then checks that the token is signed by one of them, comes from the expected issuer,
  is meant for `invoiceflow-api` (the audience), and has not expired. The person and the role
  come from the token, so a request body that names someone else changes nothing.
- **Roles.** `clerk`, then `ap_manager`, then `admin`; each can do what the ones before it can.
  The approval rules from section 4 stay the same, and only an admin may run the ERP syncs.

| Demo user | Role | What they can do |
|---|---|---|
| clara | clerk | Upload, correct, approve clean invoices up to IDR 25M, reject |
| mona, milan | ap_manager | Approve any amount, override exceptions (not on their own edits) |
| adam | admin | All of that, plus the ERP syncs of purchase orders and suppliers |

The passwords are `<name>-dev-pw`, in `deploy/keycloak/realm-invoiceflow.json`: demo data, not
secrets. Tests make their own tokens with a throwaway key, so `pytest` needs no Docker. Without
Docker, `backend/devidp` plays Keycloak from the same file.

## The vendor on the invoice must be the PO's vendor

Two suppliers can sell the same goods at the same price, so the lines can match the wrong PO.
Paying company A against company B's order is a classic fraud path. Comparing names letter by
letter does not work either: "PT Kopi Gunung Mas Tbk" and "Kopi Gunung Mas" are the same company.

![Vendor check: normalise both names, look them up in the supplier master, flag only a real mismatch](diagrams/18-vendor-check.png)

The **supplier master** comes from the ERP (`POST /api/suppliers`). Each supplier is stored with
the names it prints. A real mismatch makes the invoice an exception that only a manager can
override. Adding a missing alias later releases an invoice that was held only because of its name.

## Dinars have three decimals

A Kuwaiti dinar has 1000 fils, so "KWD 1.250" is one dinar and 250 fils. The amount reader was
built for rupiah, where "1.250" means one thousand two hundred and fifty. It read the dinar amount
**a thousand times too high**. It also rounded every amount to two decimals. Now the reader and the
formatter take the currency: KWD, BHD, OMR, JOD and TND keep three decimals, and their tolerances
are counted in fils.

| Printed | Currency | Read before | Read now |
|---|---|---|---|
| 1.250 | IDR | 1,250 | 1,250 |
| 1.250 | KWD | 1,250 (wrong) | 1.25 |
| 1,250.500 | KWD | 1,250,500 (wrong) | 1,250.5 |
| 12.345 | OMR | 12,345 (wrong) | 12.345 |

# 10. What is stubbed, and why

| Item | State | Why |
|---|---|---|
| Real Claude on all 100 receipts | 40 measured | Kept to ~40 calls to respect the shared subscription |
| Purchase orders and goods receipts | Derived from receipts | No public dataset pairs receipts with POs |
| Accounting system | Mock with real idempotency | A real ERP connector needs an account and a sandbox |
| OCR for new images | Local RapidOCR (CPU) | Managed OCR needs a cloud account; same seam |
| Vendor, date, invoice number | Read and grounded; measured only on 8 synthetic invoices | CORD anonymises them |
| PDFs, multi-page | Up to 10 pages, stacked into one image | A paged viewer is later work |
| Authentication | OIDC sign-in (Keycloak locally); tokens kept in the browser tab | A backend-for-frontend with httpOnly cookies is production work |
| Exchange rates | Static table, for approval limits only | A rates feed is an integration |
| Docker image | Dockerfile updated for OCR libraries, not rebuilt in this pass | Docker was kept stopped |
| CI workflow | Written, not run on GitHub | Nothing pushed (by design) |

What *was* verified: all 90 tests on SQLite (59 before the real-world pass), and the database tests on Postgres 16 (before the
last round of fixes, while Docker was running); the full browser flow with real Claude (process,
boxes, review, correct, approve with override, reject a duplicate, export), in light and dark
mode at desktop and phone width; `docker compose up` (healthy
services, ingest to export); the real-Claude eval on 40 receipts and its replay gate; the offline
eval and the CI gate, including that it fails when a metric drops; the promptfoo suite; the web
production build.

# 11. Talking about it in an FDE interview

Keep answers short. Lead with the customer outcome, then the mechanism.

**"Walk me through the project in one minute."**
AP teams lose money on errors nobody sees. I built a pipeline that extracts invoice data with
Claude, links every number to where it was read, checks it with arithmetic and a 3-way match, and
only lets confident, matching invoices skip a human. The metric is how many invoices go straight
through while errors among them stay near zero. It runs on 100 real receipts, with a baseline to
beat.

**"How do you know a value is right?"**
I don't trust the model's own confidence. The model must cite the OCR tokens it read; I check the
digits are really there. Then the numbers must add up: lines to subtotal, subtotal plus tax to
total. Each failed check lowers confidence and records a reason the reviewer sees.

**"Why not just use the LLM's confidence?"**
Models are badly calibrated. They say 0.95 for misreads. Checks I can verify are independent
evidence. In my offline run, two line-item checks halved the errors that slipped through.

**"What happens when Claude fails or refuses?"**
Every non-normal response becomes an error. The document is still created, with every field
flagged for review. Nothing is lost, nothing is auto-approved.

**"Your POs are synthetic. Isn't that cheating?"**
They are derived from real receipts and labelled as derived everywhere. Because I injected known
problems, I can measure the matcher: 96% on true lines. With a customer, the first pilot task
would be a read-only PO export from their ERP.

**"How would you take this to a real customer?"**
Shadow mode first: the system processes everything, humans still review everything, and we
compare. Measure on their documents, not public ones. Set thresholds per field from their own
corrections. Then turn on straight-through for the confident, matching slice.

**"What were the results?"**
On 40 real receipts, Claude got 99% of printed header fields right against 80% for OCR + regex,
and 87% of values needed no human against 34%. The first scoring let 92% through but 6% of them
were wrong. Reading the misses showed one cause: zero-amount modifier lines that the sum check
vouched for although they add nothing to the sum. Fixing that rule and adding a per-field
threshold for discount brought errors to 2.6%, re-scored from the cached replies with no new
calls. The fix was a better check, not a bigger model.

**"What would you build next?"**
Bring auto-accepted errors from 2.6% toward 0.5%, setting per-field thresholds from the
corrections table instead of by hand. Add vendor, date and invoice-number fields. A real OCR
engine for new layouts. A real ERP connector.

**"How did you test with real Claude without an API key?"**
Through my own Claude Code login. A small adapter runs `claude -p` headless: one turn, no tools,
the prompt on stdin, JSON back. It strips the API key from the environment so it can't bill one,
validates the reply with the same schema as the API path and retries once. Swapping to the API
later is one environment variable.

**"What was the hardest bug?"**
Goods-receipt lines were looked up by item name. One receipt listed the same dish twice, so the
second line's received quantity overwrote the first, and an injected shortage was missed. I found it because the matcher,
run on ground-truth lines, scored below 100%. Pairing by position fixed it. The lesson: measure
each component in isolation.

**"Why Sonnet and not Opus?"**
Reading a receipt is not hard reasoning. Sonnet is half the price per token. It is one setting to
change, and the eval would tell me if Opus earns its cost.

**"How does this scale?"**
The PO search scans all POs per invoice; that needs an index (by vendor, by amount) at real
volume. Extraction is one API call per document, so it parallelises easily, and the Batch API
halves the price for overnight runs.

# 12. Exercises: learn by doing

## Rebuild the matcher by hand

Delete the bodies of `similarity`, `_line_score`, `score_po`, `find_po` and `three_way_match` in
`backend/app/matching.py`. Keep the signatures. Rewrite them without help until these pass:

```
cd backend
..\.venv\Scripts\python -m pytest tests/test_units.py -k "match or po"
..\.venv\Scripts\python ..\evals\run_eval.py --llm fake
```

Target: gold-line match accuracy of at least 96%.

## Inject a bug, then find it

Make one change at a time. Run the tests and the eval. Find which signal catches it, and explain
why.

| Change | What catches it |
|---|---|
| Look up goods-receipt quantity by name, not position | The duplicate-names test; gold match accuracy drops |
| Remove `at=utcnow()` in `pipeline.log` | API tests crash: unsaved rows have no database default yet |
| Remove the UTC fix in `serializers.iso` | The timestamp test; old events show 5.5 hours off in the UI |
| Put the CORD label into each token's text | The label-leakage test |
| Treat a three-digit tail as decimals in `parse_amount` | The money tests; baseline accuracy collapses |
| Check review before duplicates in `route` | The duplicate test |
| Skip the idempotency lookup in `MockErp` | The export test's "re-run books nothing" check |
| Delete the "nothing to reconcile against" rule | Its test; auto-accepted errors go from 5.4% to 8.8% |

## Calibrate thresholds

Use `evals/results/llm.json`. For each field, look at confidence against right or wrong. The
mechanism exists (`INVOICEFLOW_FIELD_THRESHOLDS`); choose values that keep auto-accepted errors
under 1% and show how the auto-accept rate changes. Watch for overfitting: 40 receipts give only
a few wrong values per field. This is the conversation you would have with a finance controller.

## Run it for real

Log in to Claude Code, then run `evals\run_eval.py --llm claude_code --limit 40` (about 40 calls
on your subscription). Compare `opus` with `sonnet` (`INVOICEFLOW_CLAUDE_CODE_MODEL`) and effort
`low` with `medium`. Record accuracy, tokens and p95 latency for each.
Write one paragraph for a customer about which setting you would ship and why.
