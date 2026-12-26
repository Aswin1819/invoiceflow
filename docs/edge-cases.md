# Edge cases

Each case was tried during the real-world pass ([`scenarios.md`](scenarios.md)), either with
real Claude in the scenario run or with a targeted test. **Before** is what the code did when
the pass started. **Now** is what it does after. Tests are in `backend/tests/`;
`test_scenarios.py` holds the ones written in this pass. Decisions are in
[`DECISIONS.md`](../DECISIONS.md).

Legend: **Fixed** = a bug found and fixed in this pass, with a regression test. **OK** = already
right, now covered by a test or scenario. **Decision** = a judgement call, scored in
DECISIONS.md. **Deferred** = known and left for later, with the reason.

## Duplicates

| Case | Expected | Before | Now | Status |
|---|---|---|---|---|
| Same file uploaded twice | Held as duplicate | Held | Held | OK (`test_same_file_twice_is_flagged_duplicate`) |
| Same bill re-sent with a new number (INV-0912 → INV-0927, same lines and total) | Held, reason names both numbers | Held only if the vendor name matched exactly; reason gave no numbers | Held as "possible duplicate of #6 (INV-0912)"; clerk rejects | Fixed (`test_resent_bill_with_a_new_number_is_a_duplicate_and_says_why`, S4) |
| Same invoice number, same supplier, number written differently (`INV-0912` / `inv/0912`) | Held | No invoice numbers were read at all | Normalised number + supplier match, held | Fixed (`test_same_number_from_the_same_supplier_is_a_duplicate`) |
| Same invoice number from a *different* supplier | Not a duplicate; noted | Not checked | Approved, timeline notes the clash | Fixed (`test_same_number_from_another_supplier_is_not_a_duplicate`, S4) |
| Same amounts from two different suppliers (a common price list) | Not a duplicate | Held: amounts were the only key | Not held once both suppliers are read | Fixed (`test_same_amounts_from_different_suppliers_are_not_duplicates`) |
| Credit note for the full amount of an invoice | Not that invoice's twin | Held as a duplicate | Not held | Fixed (`test_a_full_credit_note_is_not_the_twin_of_its_invoice`) |
| Reviewer corrects the supplier or number into a clash | Duplicate check runs again | Not re-checked | Re-checked on edits to identity fields | Fixed (in `pipeline._correct_text`) |

## Totals, tax and rounding

| Case | Expected | Before | Now | Status |
|---|---|---|---|---|
| Total inflated by 0.9% (lines and tax are right) | Flagged | Passed: "adds up" allowed 1% | Flagged: arithmetic must agree within 0.1% or the rounding slack | Fixed (`test_inflated_total_is_flagged_for_review`, D23) |
| Cash rounding on IDR receipts (up to Rp 100) | Passes | Passed | Passes (slack IDR 100, cents 0.05) | OK (`test_totals_must_add_up_to_rounding_not_to_one_percent`) |
| Tax printed as a word ("Tax exempt") | Read as 0, not flagged | Claude gave a None value at 0.6–0.75, so it was flagged with no reason (S2, S7) | "exempt", "nil", "-" are a grounded zero | Fixed (`test_tax_printed_as_exempt_is_a_grounded_zero`) |
| VAT/GST in a foreign currency (SGD 4,905.00 with GST 9%) | Checked to the cent | Cent currencies used IDR-style rules | Currency read from "S$"; tolerances in minor units | Fixed (S5, `test_foreign_invoice_above_the_limit_waits_for_a_manager`) |
| Currency on the invoice differs from the PO | Exception | Not checked | Exception "invoice is in X but the PO is in Y" | Fixed (`test_invoice_in_another_currency_than_its_po_is_an_exception`) |
| Three-decimal currencies (KWD, BHD) | Correct minor unit | Not handled | Treated as 2 decimals | Deferred (no such supplier in scope; one table entry in `money.py`) |

## Matching against the PO

| Case | Expected | Before | Now | Status |
|---|---|---|---|---|
| Price exactly at the 1% tolerance (40,400 vs 40,000) | Passes | Passed, but so did 40,401: the limit was 1% of the *larger* price + 1.00 | Exactly 1% of the PO price passes; one rupiah more fails | Fixed (`test_price_tolerance_is_a_share_of_the_po_price_and_the_limit_itself_passes`, S2) |
| Price 6.9% over (chicken) | Exception naming the line; only a manager may override | Exception; anyone could override | Exception; clerk gets 403; manager overrides with a reason | Fixed (S2, D21) |
| Invoice for more than was received (500 billed, 300 received) | Exception | Exception | Exception | OK (S3) |
| Two partial invoices that together exceed what was received (300 + 200 vs 300) | The second is held | Both passed: each was compared alone | Second held: "300 of the 300 received were already billed" | Fixed (`test_two_partial_invoices_cannot_bill_more_than_was_received`, S3, D26) |
| The missing goods arrive later | Held invoice released by itself | Stayed in the queue until someone edited it | ERP sync re-checks and approves it | Fixed (S3, D26) |
| OCR drops spaces ("Takeawaybox750ml") or Claude adds a unit ("(pcs)") | Still the PO line | "not on PO", so the late goods receipt could not release it | Matched; product codes like "HPL754DR" still kept apart | Fixed in two steps after real runs 1 and 2 (`test_ocr_that_drops_spaces_still_matches_the_po_line`) |
| No PO number on the invoice | PO found from the lines | Found | Found (S8: 26 lines, score 1.00) | OK (S8) |
| A printed PO number that does not exist | Flagged, never silently swapped | No printed PO was read | Flagged; any auto-matched PO needs review | Fixed (`test_printed_po_that_does_not_exist_is_flagged`) |
| Vendor on the invoice differs from the PO's vendor | Flagged | Not checked | Not checked | Deferred (needs a supplier master with aliases; a name compare alone would flag "PT X" vs "X Tbk" daily) |

## Reading the document

| Case | Expected | Before | Now | Status |
|---|---|---|---|---|
| Any invoice not in the CORD dataset | Read, with citations | **Not readable** with the default provider: no OCR for new images | Local OCR (RapidOCR), citations and all | Fixed (D19; every scenario) |
| Phone photo: tilted, blurred, dim, JPEG quality 38 | Doubtful values flagged; nothing wrong auto-approved | Unreadable (as above) | Run 2: 7 values flagged with reasons, corrected, approved. **Run 3 found a real bug**: on the tilt, OCR paired each description with the next row's amount; the amounts still added up, so Claude's lines looked confident. The 3-way match caught it (exception), so nothing wrong would be paid. OCR now measures the page tilt and straightens rows before grouping | Fixed (`test_tilted_rows_keep_each_description_with_its_own_amount`, `test_local_ocr_keeps_rows_together_on_the_phone_photo`) |
| Multi-page PDF, total on page 2 | Read as one document | PDFs refused (415) | Pages stacked; 26 lines read; approved | Fixed (`test_multi_page_pdf_is_stacked_into_one_image`, S8, D25) |
| A date Claude reads cautiously ("04Dec 2026", OCR glued the words) | Not a reason to hold a clean invoice | (field did not exist) | Date threshold 0.75; amounts keep 0.85 | Decision (`test_a_cautious_date_read_does_not_hold_a_clean_invoice`, D20) |
| Upload that is not a bill (a menu, a photo of a shelf) | To a human, never approved | Approved if the numbers added up | `document_type: other` → capped, needs review | Fixed (`test_something_that_is_not_a_bill_goes_to_a_human`) |
| Upload that is not an image or PDF | 415 | 415 (checked by bytes, not the declared type) | 415 | OK (`test_upload_checks_the_bytes_not_the_declared_type`) |
| Broken PDF | 415, no crash | (no PDFs) | 415 | Fixed (`test_broken_pdf_is_refused_cleanly`) |
| Very large file (> 15 MB) | 413 | 413 | 413 | OK (`main.py` `MAX_UPLOAD`) |
| Small file that decodes to a huge image ("decompression bomb", 48 MP) | 413 | Pillow warning, then a slow decode | 413 above 40 megapixels | Fixed (`test_image_with_too_many_pixels_is_refused`) |
| PDF with 11+ pages | 413 | (no PDFs) | 413 | Fixed (`test_pdf_with_too_many_pages_is_refused`) |

## The model misbehaving

| Case | Expected | Before | Now | Status |
|---|---|---|---|---|
| Claude CLI times out | Document to review with a clear reason; no crash | To review | To review | OK (`test_timeout_fails`, `test_extraction_failure_fails_safe_to_review`) |
| Malformed or non-JSON reply | Retried once, then to review | Retried once, then to review | Same | OK (`test_invalid_json_is_retried_once`, `test_non_json_stdout_fails`) |
| Reply that is valid JSON but breaks the schema | Treated as malformed | Treated as malformed | Same | OK (`test_schema_violation_counts_as_invalid`) |
| CLI reports an error (for example a usage limit) | Clear failure, to review | Same | Same | OK (`test_is_error_is_a_clear_failure`) |

## People: approval limits, roles, two reviewers

| Case | Expected | Before | Now | Status |
|---|---|---|---|---|
| Clean invoice above the auto-approve limit (IDR 58.9M) | Waits for a manager | Auto-approved | `pending_approval` ("Awaiting manager") | Fixed (S5, D21) |
| Clerk approves above their limit | Refused, with amount and limit | Allowed | 403 "IDR 58,860,000 is above your approval limit of IDR 25,000,000" | Fixed (S5) |
| Clerk overrides an exception or duplicate | Refused | Allowed | 403 | Fixed (S2, `test_only_a_manager_overrides_and_never_on_their_own_edits`) |
| Manager overrides on an invoice they corrected | Refused (segregation of duties) | Allowed | 403 | Fixed (same test) |
| Unknown user id | Refused | Any name accepted | 403 | Fixed (`test_unknown_user_cannot_act`) |
| Foreign currency with no configured rate | Treated as above every limit | (no limits) | Needs a manager | Fixed (D21) |
| Two reviewers: clerk saves from a screen opened before the manager approved | 409 "reload", not a silent overwrite | Last write won | 409; the UI reloads | Fixed (S5, `test_a_save_from_a_stale_screen_is_refused`, D22) |
| Two requests at the same instant | One wins, the other gets 409 | Possible lost update | Version checked at commit (`version_id_col`) → 409 | Fixed (D22) |
| Real login / SSO | Identity is proven | None | None: the user id is trusted | Deferred (D21; first change before real use) |

## What is still open

- **Vendor name vs PO vendor**: needs a supplier master with aliases.
- **Linking a credit note to the invoice it reduces**, and checking it does not exceed it (D24).
- **Three-decimal currencies**.
- **SSO** in front of the API (D21).
- **Schema migrations** are additive `ALTER TABLE ADD COLUMN` at start-up (`db.add_missing_columns`);
  a real deployment wants Alembic.
- **Live exchange rates**: the static table is only for approval limits.
- **PDF text layers** are OCRed like scans (D25).
