# InvoiceFlow+

Invoice automation for finance operations. It reads real receipt images, extracts the amounts
and line items with Claude, links every value back to the spot on the page where it was read,
and checks the invoice against the purchase order and the goods receipt (a 3-way match). It
also catches duplicates and sends anything doubtful to a human review queue. Reviewer
corrections are logged, and approved invoices are exported to a (mock) accounting system with
idempotent writes.

> **Results on 40 real receipts with Claude:** 98.9% header-field accuracy, 87.7% of values
> auto-accepted with no human touch (3.0% of those wrong), 84.6% 3-way-match accuracy, against
> 80.0% / 34.1% (6.8% wrong) / 56.4% for an OCR + regex baseline. Details in [Evaluate](#evaluate).
>
> **Eight real-world AP scenarios** (perfect match, price creep, partial delivery, a re-sent
> duplicate, an SGD invoice above the clerk's limit, a phone photo, a credit note, a 2-page PDF
> with no PO number) run end to end with real Claude: see [`docs/scenarios.md`](docs/scenarios.md)
> and the edge-case table in [`docs/edge-cases.md`](docs/edge-cases.md).

![Review screen: the receipt with a box around every cited value, next to the extracted fields](docs/images/document-review.jpg)

---

## The problem

Accounts-payable teams still key in, or at least check, most invoices by hand. Rule-based
capture breaks on every new layout. The expensive errors are not the misreads a person catches.
They are the ones nobody catches: a wrong total that gets paid, a duplicate paid twice, a price
creep against the PO that nobody compares. So the product question is less "how accurate is
extraction?" and more **"how many invoices can skip a human without wrong numbers reaching the
ledger?"** That ratio is the metric this project reports.

## What it does

```
upload ─► OCR tokens ─► Claude extraction ─► validate ─► duplicate? ─► 3-way match ─► route
          (with boxes)   (JSON schema,        (grounding +                (PO + goods   │
                          per-field conf,      arithmetic                  receipt)     │
                          cited token ids)     → calibrated conf)                       │
     ┌────────────────┬─────────────────┬────────────────────────────────────────────────┤
     ▼                ▼                 ▼                                                ▼
 duplicate       needs_review       exception                                approved (STP)
 (held)          (low-confidence    (PO / receipt                                    │
                  field)             disagrees)                                      ▼
     └───── reviewer corrects → re-validated + re-matched → approve / reject ──► export → mock ERP
```

- **Citations.** The model cites OCR token ids, never coordinates. We turn the ids into a box
  and check that the cited text really contains the value.
- **Calibrated confidence.** The model's own confidence is capped when a value isn't grounded
  or the arithmetic fails (lines ≠ subtotal, subtotal + tax ≠ total). It is lifted when an
  independent check passes. Every cap gives a reason, shown in the UI.
- **Who sent it.** Besides amounts, Claude reads the document type (invoice, credit note,
  receipt, other), supplier, invoice number, date, currency and printed PO number, each grounded
  in the cited text like the amounts.
- **3-way match.** Unit price within 1% of the PO price (exactly 1% passes). Invoiced quantity,
  plus what earlier approved invoices already billed on that PO line, no more than received.
  Every line must be on the PO, and the currency must match. The PO is the one the uploader
  typed, else the one printed on the invoice, else found by line similarity and price.
- **Duplicates.** An identical file; the same invoice number from the same supplier; or the
  same amounts re-sent under a new number. The same number from a *different* supplier is noted,
  not held.
- **Sign-in.** OpenID Connect: the web app signs in with Authorization Code + PKCE against
  Keycloak (in compose) or the customer's Okta or Entra ID. The API checks every token (signature
  via JWKS, issuer, audience, expiry) and reads the user and role only from it (D27).
- **Roles and limits.** An AP clerk approves clean invoices up to IDR 25M; a finance manager
  approves above that and overrides exceptions, but not on an invoice they corrected themselves.
  Only an admin runs the ERP syncs.
  Clean invoices above the auto-approve limit wait as "awaiting manager". Foreign amounts are
  converted for the limits only.
- **Review.** A queue sorted by lowest confidence. You can edit fields and lines inline; each
  edit is logged in `corrections` and re-runs the checks. Two people on one invoice: a save from
  an out-of-date screen gets "changed by someone else; reload" (409), never a silent overwrite.
- **Credit notes** never go through the PO match or auto-approval, and export as vendor credits.
- **Input.** PNG, JPEG and PDF (up to 10 pages, stacked into one image). Documents outside the
  dataset are read by a local OCR engine (RapidOCR), so they get citation boxes too.
- **Supplier master.** The vendor on the invoice must be the PO's vendor. Names are compared
  without case, punctuation or legal forms (PT, Ltd, Tbk, GmbH ...), and known aliases pass; a real
  mismatch is an exception (D28).
- **Any currency's decimals.** Rupiah has none, dinars (KWD, BHD, OMR, JOD, TND) have three:
  "KWD 1.250" is read as 1.25, not 1,250 (D29).
- **ERP sync and export.** `POST /api/purchase-orders` and `POST /api/suppliers` load POs, goods
  receipts and the supplier master, and re-check invoices that were waiting on them. Export sends one bill or vendor credit per
  document with an idempotency key, so re-running an export never double-books.

## Data: real, plus one derived layer

- **Receipts:** [CORD-v2](https://huggingface.co/datasets/naver-clova-ix/cord-v2) test split.
  That is 100 real, photographed Indonesian receipts with human-verified OCR words, word boxes,
  and labelled totals and line items. Licence CC-BY-4.0. `scripts/fetch_data.py` downloads it
  into `data/raw/`, which is git-ignored.
- **Purchase orders and goods receipts are derived, not real.** No public dataset pairs
  receipts with POs, so `scripts/derive_pos.py` generates one PO and one goods receipt per
  receipt, deterministically. About 30% of them get an injected discrepancy (price, short
  receipt, line not on PO, or no PO). The vendor names are fictitious. Because we know what was
  injected, the match logic gets a real accuracy number.

## Screenshots

| Dashboard | 3-way match (dark mode) | Mobile |
|---|---|---|
| ![Dashboard with stats and the document list](docs/images/dashboard.jpg) | ![Match panel showing a price that differs from the PO](docs/images/three-way-match-dark.jpg) | ![Document page on a phone](docs/images/mobile-document.jpg) |

The UI is Next.js with a three-layer token system in Tailwind CSS (OKLCH palette primitives,
semantic tokens such as `--primary` and `--danger`, and component tokens for controls, cards and
motion): slate neutrals, an emerald accent, semantic success / warning / danger / info colours,
shadcn-style components on Radix primitives, and the Inter font with tabular figures for amounts.
It has light and dark mode, works down to phone width, honours reduced motion, and meets WCAG AA:
text at 4.5:1 or better, and focus rings and form-field borders at 3:1 or better in both themes.

## Architecture

| Layer | Where | Notes |
|---|---|---|
| API | `backend/app/main.py` (FastAPI) | thin HTTP layer; contract in [`docs/API.md`](docs/API.md) |
| Pipeline | `backend/app/pipeline.py` | **start reading here**: ingest, route, corrections, approve |
| Sign-in | `backend/app/auth.py`, `web/lib/oidc.ts` | JWT checks and roles; PKCE in the browser; `backend/devidp/` plays Keycloak without Docker |
| Suppliers | `backend/app/suppliers.py` | name keys, aliases, vendor-vs-PO check |
| OCR | `backend/app/ocr.py` | CORD lookup by image hash, then local RapidOCR; the seam for Textract and the like |
| Extraction | `backend/app/extraction/` | `prompt.py`, `schema.py`, `llm.py` (Claude Code / Anthropic / Fake / Replay), `validate.py`, `baseline.py` |
| Matching | `backend/app/matching.py` | PO lookup + 3-way match |
| Export | `backend/app/erp.py` | mock ERP with idempotency keys |
| Storage | `backend/app/models.py` | SQLite by default, Postgres in Docker Compose (same code, both tested) |
| Web | `web/` (Next.js, Tailwind) | dashboard, add invoices / samples, review queue, document view with citation boxes, exports |
| Evals | `evals/run_eval.py`, `evals/promptfoo/` | corpus metrics + CI gate; promptfoo per-receipt suite |
| CI | `.github/workflows/ci.yml` | ruff, ESLint, Prettier, pytest on SQLite and Postgres, web build, eval quality gate |

Ports: API **8101**, web **3101**, Postgres **5501**, Keycloak or the dev IdP **8301**.

## How to run

Prerequisites: Python 3.11+, Node 20+. Docker is optional.

```powershell
git clone https://github.com/Aswin1819/invoiceflow.git
cd invoiceflow
```

**1. Data (once).** This downloads about 220 MB.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r backend\requirements.txt
.venv\Scripts\python scripts\fetch_data.py
.venv\Scripts\python scripts\derive_pos.py
```

Optional: `copy .env.example .env` and edit it. The API reads `.env` at start-up; variables
already set in your shell win.

**2a. Without Docker (SQLite)**: the path tested end to end on Windows. The first command
starts `backend/devidp`, a small sign-in server that plays Keycloak from the same realm file.

```powershell
.venv\Scripts\python -m uvicorn devidp.app:app --app-dir backend --port 8301
```

```powershell
.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --port 8101
```

```powershell
cd web; npm install; npm run dev
```

Open http://localhost:3101 and sign in with a demo user from
[`deploy/keycloak/realm-invoiceflow.json`](deploy/keycloak/realm-invoiceflow.json):

| User | Password | Role |
|---|---|---|
| clara | clara-dev-pw | clerk: approves clean invoices up to IDR 25M |
| mona, milan | mona-dev-pw, milan-dev-pw | ap_manager: any amount, overrides |
| adam | adam-dev-pw | admin: also the ERP syncs |

These are fake demo accounts for local use only. Then go to **Add invoices** and click
**Process** on any real receipt.

**2b. With Docker (Postgres + Keycloak):** verified on 2026-12-27 (Docker 29.10). All four
services report healthy. In a browser, the web app sends you to Keycloak's sign-in page (PKCE
S256), and after you sign in as clara it returns to the page you started from as "Clara Clerk ·
AP clerk". A sample is processed and its image loads with the token, and signing out goes through
Keycloak and back to the sign-in screen. Over the API: no token gives 401 and a wrong password
401. Tokens for clara, mona and adam resolve to clerk, ap_manager and admin, and only adam may run
the supplier sync. Keycloak used about 610 MB under its 1 GB cap.

Sign in with the same demo users as in 2a. Keycloak's own admin console is at
http://localhost:8301 (admin / admin, local only).

```powershell
docker compose up --build      # fetch the data on the host first (step 1); ./data is mounted
docker compose down            # when done; add -v to also drop the Postgres volume
```

Inside the container there is no Claude Code CLI, so the API uses `ANTHROPIC_API_KEY` if set,
else the offline fake (`/api/health` says which). If `./data` is a link to another drive that
Docker can't follow, set `INVOICEFLOW_HOST_DATA` to the real folder.

**Which LLM runs.** `LLM_PROVIDER` picks the backend; `/api/health` shows the active one.

| `LLM_PROVIDER` | Uses | Notes |
|---|---|---|
| `claude_code` | Your Claude Code login (`claude auth login`), via `claude -p` headless | Default for local runs. Usage counts against your Claude subscription; no API key. Sends OCR text only, no image. Model: `INVOICEFLOW_CLAUDE_CODE_MODEL` (default `opus`). |
| `anthropic` | `ANTHROPIC_API_KEY` (or `ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart`) | Billed per token. Structured outputs, image + OCR text. |
| `fake` | Nothing | Offline: the regex baseline dressed as an LLM reply. Tests and CI. |
| `auto` (default) | `claude_code` if the CLI is installed, else `anthropic` if a key is set, else `fake` | Inside Docker there is no CLI, so it falls to the key or fake. |

The `claude_code` provider removes `CLAUDECODE` and `ANTHROPIC_API_KEY` from the CLI's
environment, so it can't nest inside a Claude Code session or bill a key by accident.
`CLAUDE_CODE_OAUTH_TOKEN` passes through if set.

**Tests and lint**

```powershell
cd backend; ..\.venv\Scripts\python -m pytest
```

```powershell
.venv\Scripts\pip install ruff; .venv\Scripts\ruff check .; .venv\Scripts\ruff format --check .
```

```powershell
cd web; npm run lint; npm run format:check; npm run typecheck
```

All tests run offline on three committed CORD fixture receipts. To run them on Postgres, set
`INVOICEFLOW_TEST_DATABASE_URL=postgresql+psycopg://...`.

## Evaluate

```powershell
.venv\Scripts\python evals\run_eval.py --llm claude_code --limit 40  # real Claude on your subscription, 40 receipts
.venv\Scripts\python evals\run_eval.py --llm replay --limit 40       # re-score those cached replies, no calls
.venv\Scripts\python evals\run_eval.py --llm fake                    # offline, all 100 receipts
.venv\Scripts\python evals\run_eval.py --llm anthropic               # live API (key needed); replies cached too
```

Keep real runs small: one CLI call per receipt (plus at most one retry), and it uses your
subscription. Replies are cached in `evals/cache/`, so re-runs are free.

The run writes [`evals/report.md`](evals/report.md). It reports field accuracy (on printed
fields only, and also counting correctly-absent fields), line-item precision, recall and F1,
docs fully correct, the auto-accept rate and **the error rate among auto-accepted values**, 3-way
match accuracy (on extracted lines and on ground-truth lines), cost per document, and p50/p95
latency, all next to the OCR + regex baseline.

**Current numbers: real Claude, 40 receipts.** `claude-opus-5-5` through the Claude Code CLI on
the user's subscription (OCR text only, effort `low`), first 40 test receipts, re-recorded
2026-12-26 after the prompt gained the text fields:

| Metric | OCR + regex baseline | Real Claude |
|---|---|---|
| Header field accuracy (printed fields) | 80.0% | **98.9%** |
| Line-item F1 | 79.6% | **89.8%** |
| Docs fully correct | 42.5% | 65.0% |
| Auto-accepted (no human) | 34.1% | **87.7%** |
| Errors among auto-accepted values | 6.8% | **3.0%** |
| 3-way match accuracy | 56.4% | **84.6%** (94.9% on gold lines) |
| Latency p50 / p95 | — | 10 s / 12 s (CLI start-up, shared subscription) |
| Tokens per receipt | — | ~3,300 in / ~570 out (subscription, no per-call $) |

40 calls, 0 errors. The first scoring auto-accepted 92.2% with 6.0% wrong; most of those were
zero-amount modifier lines that the sum check had wrongly vouched for. A rule for those lines and
a stricter discount threshold (per-field thresholds, `INVOICEFLOW_FIELD_THRESHOLDS`) brought it to
2.6%, re-scored from the same cached replies with no new calls. Re-recording all 40 replies with
the longer prompt gave 3.0% (8 values instead of 7): within run-to-run noise on 40 receipts,
and right at the CI ceiling. One remaining "error" is a value
Claude read correctly that the CORD labels leave out; see the notes in
[`evals/report.md`](evals/report.md). The offline
numbers on all 100 receipts (fake client, not Claude) are in
[`evals/report.fake.md`](evals/report.fake.md).

The promptfoo suite (per-receipt assertions for each field and for citations) runs like this:

```powershell
cd evals\promptfoo; $env:PROMPTFOO_PYTHON="..\..\.venv\Scripts\python.exe"; npx promptfoo@0.128.0 eval
```

**CI quality gate:** CI replays the 40 committed real Claude replies in `evals/cache/` and
fails the build if any metric in [`evals/gate.claude.json`](evals/gate.claude.json) drops (or
goes missing). Without a cache it gates the offline pipeline with `evals/gate.json`.

## Tradeoffs and limits

- **Measured on receipts, exercised on invoices.** The metrics come from CORD receipts, which
  have no supplier, number or date (anonymised). The B2B fields are exercised by the eight
  synthetic scenarios, not measured at scale.
- **PDFs are OCRed as images**, even when they have a text layer, and pages are stacked into one
  tall image rather than shown as pages (D25).
- **Local OCR is CPU-bound**: 2–5 s a page, plus about 100 MB of dependencies (D19).
- **The confidence caps are hand-tuned** on this dataset. With real traffic, calibrate them
  from the `corrections` table (exercise 3 in LEARNING.md).
- **The PO search is O(#POs) per invoice** and uses no "already consumed" state. That is fine
  for a demo, not for 100k open POs.
- **Tokens live in the browser tab** (`sessionStorage`), with no refresh tokens. Production
  would add a backend-for-frontend with an httpOnly cookie (D27).
- **Suppliers are matched by name**, not yet by tax id (D28).
- **Static exchange rates**, used only for approval limits (`INVOICEFLOW_FX`).
- **One API process.** Exports are serialised with an in-process lock. Several API workers
  would need a row lock (`SELECT ... FOR UPDATE`) in Postgres instead.

See [`DECISIONS.md`](DECISIONS.md) for the reasoning behind each of these choices,
[`LEARNING.md`](LEARNING.md) for a guided tour of the code, and
[`CUSTOMER_BRIEF.md`](CUSTOMER_BRIEF.md) for the one-page customer view.

A 37-page illustrated learning guide (with a chapter on the real-world scenarios) is in
[`docs/guide/invoiceflow-guide.pdf`](docs/guide/invoiceflow-guide.pdf). Source: `docs/guide/guide.md`
and `docs/guide/diagrams/*.mmd`. Rebuild with `cd docs/guide && npm install && npm run build`.

## License

[MIT](LICENSE). The CORD receipts are CC-BY-4.0 (NAVER Clova).
