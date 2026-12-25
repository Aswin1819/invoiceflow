# Learning guide

This is a tour of the code in the order that builds understanding fastest, followed by the
design ideas worth being able to defend in an interview, and then exercises. Plan on about
2–3 hours for the reading and a weekend for the exercises.

## Reading order

1. **`docs/API.md`** (10 min). The lifecycle diagram and the shapes. Everything else exists to
   produce these JSON objects.
2. **`backend/app/pipeline.py`** (30 min). The spine. Read `ingest()` from top to bottom, then
   `route()`, and read the module docstring on routing order. Then read `correct_field()` →
   `_after_edit()` → `revalidate()`: a human edit re-runs the checks.
3. **`backend/app/ocr.py`** (10 min). What a "document" is: tokens with boxes and line numbers.
   Note `region()`: that is all a citation is. Note that `tokens_from_cord()` deliberately drops
   the ground-truth `category` labels.
4. **`backend/app/extraction/prompt.py` and `schema.py`** (15 min). Exactly what Claude sees and
   must return. Run this to see a rendered prompt:
   `.venv\Scripts\python -c "import sys,json; sys.path.insert(0,'backend'); from app.ocr import tokens_from_cord; from app.extraction.prompt import render_tokens; print(render_tokens(tokens_from_cord(json.load(open('backend/tests/fixtures/raw/cord/docs/cord-test-034.json',encoding='utf-8')))))"`
5. **`backend/app/extraction/llm.py`** (20 min). One interface, four clients. Look at how
   `ClaudeCodeClient` runs `claude -p` with no tools and validates the JSON it gets back (one
   retry), how `AnthropicClient.extract` treats every non-`end_turn` stop as a failure, and how
   `ReplayClient.key()` hashes *everything* that could change the answer (model, system prompt,
   schema, OCR text, image).
6. **`backend/app/extraction/validate.py`** (25 min). The most important file for the product.
   Grounding caps, arithmetic caps and lifts, and the `locked` flag for human-corrected values.
   Ask yourself: why does a passed check *lift* confidence, but only when grounding didn't fail?
7. **`backend/app/matching.py`** (20 min). `find_po` → `score_po` → `_line_score` (price-aware),
   then `three_way_match`. Note that goods-receipt lines are matched to PO lines **by position**,
   not by name.
8. **`backend/app/erp.py`** (10 min). The idempotency key.
9. **`backend/app/money.py`** (10 min). Why "25.000" is twenty-five thousand here.
10. **`scripts/derive_pos.py`** (10 min). How derived ground truth for matching is made, and why
    it is deterministic.
11. **`evals/run_eval.py`** (30 min). `run_system` → `summarise` → `write_report`. Understand
    `auto_accepted_error_rate` and the oracle match row before you read any number.
12. **`backend/tests/`** (20 min). `conftest.oracle_reply` builds a *perfect* model reply from
    the labels; most API tests start from it and break one thing.
13. **`web/app/documents/[id]/page.tsx` + `web/components/document/ReceiptViewer.tsx`** (20 min).
    How a bbox in image pixels becomes a percentage-positioned overlay.

## Key design decisions (be able to explain these)

- **"How many invoices skip a human without errors reaching the ledger"** is the metric, not
  raw accuracy. Lowering the review threshold raises straight-through processing and also the
  error rate among auto-accepted values. The offline eval shows this directly: the baseline and
  the fake client extract *identical* values, but the fake claims 0.9 confidence instead of 0.6,
  so it auto-accepts 79% of values versus 32%, at a 5.4% versus 3.7% error rate.
- **Never trust self-reported confidence alone** (DECISIONS D4). Citations make values checkable
  (D3). Arithmetic is free, independent evidence.
- **Fail safe.** Any extraction failure (API error, refusal, schema failure, invalid JSON) still
  produces a document, with every field flagged for review. Nothing is lost and nothing is
  silently auto-approved.
- **Routing order** (D8): fix the data before you call it a business exception.
- **Separate what you measure from what you trust.** The oracle match row tells you whether a
  low match score is the matcher's fault or the extractor's.
- **Derived data is labelled as derived everywhere** (D10). In a client conversation you lose
  credibility the moment synthetic data looks like it is passed off as real.
- **Idempotent integrations** (D12): the property that keeps finance teams trusting automation.

## Exercises

### 1. Rebuild a module without AI: `matching.py`

Delete the bodies of `similarity`, `_line_score`, `score_po`, `find_po` and `three_way_match`.
Keep the signatures and docstrings. Re-implement them by hand until both of these pass:

```powershell
cd backend; ..\.venv\Scripts\python -m pytest tests/test_units.py -k "match or po"
..\.venv\Scripts\python ..\evals\run_eval.py --llm fake
```

Target: oracle match accuracy ≥ 96%. Stretch goal: beat it by handling the "two shops sell the
same item at the same price" case (`cord-test-073`/`079`).

### 2. Bugs to inject and debug

Make each change, run the tests and the eval, and find which signal catches it. Then explain
why. The first three are bugs I actually hit while building this.

| # | Inject this | What should catch it |
|---|---|---|
| a | In `matching.three_way_match`, look up received quantity by description (`{g["description"]: g["received_qty"]}`) instead of by position | `test_duplicate_item_names_use_positional_goods_receipt`; oracle match accuracy drops |
| b | In `pipeline.log`, remove `at=utcnow()` | API tests crash with `'NoneType' has no attribute 'isoformat'`. Why do unflushed ORM rows have no default yet? |
| c | In `serializers.iso`, return `dt.isoformat()` without the UTC fix | `test_timestamps_are_utc_labelled`; in the UI, old events show up 5.5 hours off from new ones (SQLite drops timezones) |
| d | In `ocr.tokens_from_cord`, put `t["category"]` into the token text | `test_prompt_never_contains_ground_truth_labels`. This is label leakage, and it would inflate every eval number |
| e | In `money.parse_amount`, treat a 3-digit tail as decimals | `test_parse_amount`; baseline accuracy collapses |
| f | In `pipeline.route`, check `needs` before `duplicate_of` | `test_same_file_twice_is_flagged_duplicate`. Which real-world loss does this ordering prevent? |
| g | In `erp.MockErp.create_bill`, skip the idempotency lookup | the export test's "re-run books nothing new" assertion |
| h | In `validate.reconcile`, delete the `elif lines:` branch | `test_lines_with_nothing_to_reconcile_against_need_review`; the offline auto-accepted error rate goes from 5.4% to 8.8% |
| i | In `validate.CheckedField.lift`, drop the `not self.reasons` guard | `test_value_not_in_cited_text_is_capped` may still pass: work out why, then write the test that would catch it |

### 3. Calibrate thresholds from real data

Ingest all 100 receipts (or run the eval). For each field, plot confidence against correct or
incorrect (`evals/results/llm.json` has both). Per-field thresholds already exist
(`INVOICEFLOW_FIELD_THRESHOLDS`, `Thresholds` in `validate.py`): choose values that keep the
auto-accepted error rate under 1%, and show the change in STP. Then ask how many wrong values
per field your choice rests on. This is the conversation you would have with a finance controller.

### 4. Run it for real

With your Claude Code login: `python evals/run_eval.py --llm claude_code --limit 40` (about 40
calls on your subscription). Compare `INVOICEFLOW_CLAUDE_CODE_MODEL=opus` with `sonnet`, and
effort `low` with `medium` (`INVOICEFLOW_CLAUDE_CODE_EFFORT`). Record accuracy, tokens and p95
latency for each. Later, with an API key, `--llm anthropic` adds the image. Commit `evals/cache/`
and CI re-scores those replies with `gate.claude.json`. Write the result up in one paragraph as if
for a customer.
