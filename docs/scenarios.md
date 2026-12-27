# Real-world scenarios

Eight things that happen in a real accounts-payable (AP) team, run end to end through
InvoiceFlow+ with real Claude. Everything here is invented: the company, the suppliers,
the documents and the people. The invoices are rendered by
[`scripts/make_scenarios.py`](../scripts/make_scenarios.py) into
[`scenarios/invoices/`](../scenarios/invoices/), and
[`scripts/run_scenarios.py`](../scripts/run_scenarios.py) plays every step through the
same HTTP API the web UI uses. The latest result is in
[`scenarios/results/run-claude.json`](../scenarios/results/run-claude.json).

## The setting

**Nusa Rasa Group** runs restaurants in Jakarta and one outlet in Singapore. Its books are
in Indonesian rupiah (IDR). A central AP team pays about 40 suppliers.

| Person (demo user, role) | Does | May approve |
|---|---|---|
| AP clerk (clara, `clerk`) | Uploads invoices, fixes misread values, approves clean invoices, rejects bad ones | Up to IDR 25,000,000. Never an exception or a possible duplicate. |
| Finance manager (mona or milan, `ap_manager`) | Signs off big invoices and exceptions | Any amount; exceptions and duplicates with a written reason, but not on an invoice they edited themselves |
| Administrator (adam, `admin`) | Runs the ERP syncs: purchase orders, goods receipts, the supplier master | As a manager |

Everyone signs in (OIDC; Keycloak in docker compose, `backend/devidp` without Docker), and the
API takes the person and role from the signed token. The scenario runner signs in the same way,
through a dev-only scripts client. The rules come from the settings (`INVOICEFLOW_APPROVAL_LIMITS`,
`INVOICEFLOW_AUTO_APPROVE_LIMIT`, `INVOICEFLOW_FX`, `INVOICEFLOW_PRICE_TOLERANCE`), so a real
company would set its own.

How an invoice moves:

```
upload -> OCR -> Claude reads it -> checks (grounding, arithmetic) -> duplicate check
       -> 3-way match (invoice vs purchase order vs goods receipt) -> route:
          duplicate | needs review | exception | waiting for manager | approved
       -> month end: export approved invoices to the ERP (bills and vendor credits)
```

The purchase orders (POs) and goods receipts (GRs) come from the ERP through
`POST /api/purchase-orders`, the way a nightly sync would deliver them
([`scenarios/purchase_orders.json`](../scenarios/purchase_orders.json)).

## The eight scenarios

### S1. A perfect invoice pays itself

- **Who:** PT Kopi Gunung Mas, coffee beans. Invoice INV/KGM/2026/0457, IDR 9,157,500 with
  PPN 11%. It prints PO-NR-2026-0101, and the goods receipt says everything arrived.
- **Goal:** nobody touches it.
- **Good looks like:** every value is read with a citation and adds up, the printed PO is
  used, all three documents agree, and the invoice is under the auto-approve limit, so it is
  approved automatically and waits for the month-end export.

### S2. The supplier charged more than agreed

- **Who:** PT Segar Pangan Nusantara, fresh produce (no PPN). Chicken breast is invoiced at
  62,000/kg but the PO says 58,000 (+6.9%). Shallots are invoiced at 40,400 against 40,000:
  exactly the 1% tolerance.
- **Goal:** catch the chicken price, let the shallots through, and have the right person decide.
- **Good looks like:** an exception that names the chicken line, with shallots marked OK. The
  clerk cannot override it (403). The finance manager approves with a reason ("supplier will
  send a credit note for the difference"), which goes into the audit trail.

### S3. Only part of the order arrived

- **Who:** CV Kemasan Prima, packaging. The PO is for 500 takeaway boxes, but the goods receipt
  shows only 300 arrived. The supplier invoices all 500.
- **Goal:** pay only for what arrived, and stop two partial invoices from adding up to more
  than arrived.
- **Good looks like:**
  1. Invoice for 500 → exception "invoiced 500 but only 300 received". The clerk rejects it
     and asks for a corrected invoice.
  2. Corrected invoice for 300 → approved automatically.
  3. An invoice for the other 200, sent before they arrive → exception "300 of the 300
     received were already billed".
  4. The ERP sync posts the second goods receipt (200 more boxes) → the waiting invoice is
     re-checked by itself and approved.

### S4. The same bill, twice

- **Who:** PT Bersih Selalu, cleaning supplies. INV-0912 is paid in the normal way. Two weeks
  later the same bill comes back as INV-0927: same lines, same total, new number. Then a
  different supplier, CV Sumber Es Kristal (ice), also sends an invoice numbered INV-0912.
- **Goal:** never pay twice, and don't block an innocent supplier who uses the same numbering.
- **Good looks like:** INV-0927 is held as a possible duplicate of INV-0912, with both
  numbers in the reason, and the clerk rejects it. The ice supplier's INV-0912 is *not* a
  duplicate: different supplier. The timeline notes the clash, and the invoice is approved.

### S5. A foreign-currency invoice above the clerk's limit

- **Who:** Lumen Kitchen Equipment Pte Ltd (Singapore), oven parts for the Singapore outlet.
  SGD 4,905.00 including GST 9%, against a PO in SGD.
- **Goal:** check it in its own currency, but apply approval limits in rupiah.
- **Good looks like:** the currency is read from the "S$" on the page, and the match runs in
  SGD with cent-level tolerance. Converted at the configured rate it is about IDR 58.9M, above
  the 25M auto-approve limit, so it waits for a manager. The clerk's approval is refused (403,
  with the amount and the limit); the manager's goes through. The clerk then saves a change
  from the screen they opened before the approval, and gets a 409 "changed by someone else;
  reload". It is not silently overwritten.

### S6. A phone photo of a crumpled invoice

- **Who:** Segar Pangan again, photographed in a dim kitchen: tilted, soft, unevenly lit and
  heavily compressed.
- **Goal:** don't trust what can't be read; make fixing it quick.
- **Good looks like:** the values that OCR mangled are flagged, each with the reason it is
  doubted. The clerk types the right values from the paper, the checks run again, and with
  every number now consistent and matching the PO, it is approved.

### S7. A credit note

- **Who:** Segar Pangan sends credit note CN/SPN/2026/0031 for IDR 200,000: the chicken price
  difference from S2.
- **Goal:** book it as money the supplier owes us, never pay it.
- **Good looks like:** it is recognised as a credit note. It is not matched against a PO and
  never auto-approved, and it is not confused with an invoice for the same amount. After the
  clerk approves it, the export sends it to the ERP as a `vendor_credit`, not a `bill`.

### S8. A two-page PDF with no PO number

- **Who:** PT Dapur Lengkap, kitchen consumables. A scanned PDF, 26 lines over two pages, with
  the total on page 2. The supplier forgot to print the PO number.
- **Goal:** read both pages and find the PO anyway.
- **Good looks like:** the pages are stacked into one image, so every value still has a
  citation box. The PO is found from the line items (PO-NR-2026-0108), and the invoice is
  approved automatically (IDR 21.3M, under the limit).

Then **month end**: the clerk exports. Every approved invoice becomes one ERP bill, the
credit note becomes one vendor credit, and running the export again books nothing new
(idempotency keys).

## Results (real Claude, Claude Code login)

Five full runs were made (each uses about 12 Claude calls):

| Run | As expected | What it found |
|---|---|---|
| 1 | 20 of 24 | "Tax exempt" flagged as a missing value (S2, S7); cautious date reads held clean invoices (S3, S4); OCR text without spaces ("Takeawaybox750ml") not matched to its PO line, so the late goods receipt could not release S3 |
| 2 | 22 of 24 | Claude wrote "Takeaway box 750ml (pcs)": the unit word still broke the match; one date at 0.8 |
| 3 | 23 of 24 | On the tilted photo, OCR paired each item with the next row's amount. Every line still added up, so nothing was flagged, and the 3-way match caught it as an exception |
| 4 | **24 of 24** | All steps as expected; 12 documents, 10 exported (9 bills, 1 vendor credit), 2 rejected, 17 corrections |
| 5 | **24 of 24** | Re-run after real sign-in and the supplier master were added: every step signed in as clara, mona or adam, and the supplier master was loaded first. Same outcome as run 4 |

Steps of the last run:

| Scenario | Action | Result | As expected |
|---|---|---|---|
| setup | ERP sync loads 8 POs and goods receipts | 8 created, 0 updated | yes |
| S1 clean match | upload Kopi Gunung Mas invoice | approved; match matched | yes |
| S2 price mismatch | upload Segar Pangan invoice (chicken +6.9%, shallots +1.0%) | exception; match mismatch; lines {'Chicken breast, fresh': 'price_mismatch', 'Shallots': 'ok', 'Red chilli': 'ok', 'T... | yes |
| S2 price mismatch | clerk tries to approve with an override | HTTP 403: only a finance manager can approve an exception or a possible duplicate | yes |
| S2 price mismatch | finance manager approves with override | HTTP 200: approved | yes |
| S3 partial delivery | upload Kemasan Prima invoice for 500 boxes (300 received) | exception; match mismatch | yes |
| S3 partial delivery | clerk rejects it and asks for a corrected invoice | HTTP 200: rejected | yes |
| S3 partial delivery | upload corrected invoice for the 300 boxes | approved; match matched | yes |
| S3 partial delivery | upload invoice for the other 200 boxes before they arrive | exception; match mismatch | yes |
| S3 partial delivery | ERP sync posts the second goods receipt (200 more boxes) | rechecked [5]; approved; match matched | yes |
| S4 duplicates | upload Bersih Selalu INV-0912 | approved; match matched | yes |
| S4 duplicates | same bill re-sent two weeks later as INV-0927 | duplicate; match mismatch; duplicate of #6 | yes |
| S4 duplicates | clerk rejects the duplicate | HTTP 200: rejected | yes |
| S4 duplicates | Sumber Es also sends an INV-0912 | approved; match matched; note: #6 has the same invoice number from a different supplier: not a duplicate | yes |
| S5 foreign currency | upload Lumen SGD invoice with GST (about IDR 58.9M) | pending_approval; match matched | yes |
| S5 foreign currency | clerk tries to approve | HTTP 403: IDR 58,860,000 is above your approval limit of IDR 25,000,000: a finance manager must approve it | yes |
| S5 foreign currency | finance manager approves | HTTP 200: approved | yes |
| S5 foreign currency | clerk saves an edit from the screen opened before the approval | HTTP 409: invoice #9 was changed by someone else since you opened it (version 6, yours 5); reload it and check again | yes |
| S6 phone photo | upload a dim, tilted, blurred phone photo | needs_review; match matched; flagged: subtotal, line 1, line 2, line 3, line 4 | yes |
| S6 phone photo | clerk corrects the flagged values from the paper | 5 corrections -> approved; match matched | yes |
| S7 credit note | upload Segar Pangan credit note for the chicken price | exception; match credit_note | yes |
| S7 credit note | clerk approves it as a supplier credit | HTTP 200: approved | yes |
| S8 multi-page PDF, no PO | upload a 2-page scanned PDF with 26 lines and no PO number | approved; match matched; PO PO-NR-2026-0108 (['auto-matched by line items (score 1.00)']); 26 lines | yes |
| month end | export approved invoices to the ERP | batch 1: 10 documents; ERP has 9 bills, 1 vendor credit(s) | yes |

Final stats: `{"total": 12, "by_status": {"exported": 10, "rejected": 2}, "review_queue": 0, "straight_through_rate": 0.583, "corrections": 17}`.

## Run it yourself

```powershell
python scripts/make_scenarios.py            # only if you change the scenarios
cd backend; uvicorn devidp.app:app --port 8301   # sign-in (or Keycloak via docker compose)
cd backend; uvicorn app.main:app --port 8101     # empty database, LLM_PROVIDER=claude_code
python scripts/run_scenarios.py --out scenarios/results/run-claude.json   # dev IdP or Keycloak on :8301
```

With `LLM_PROVIDER=fake` the run still works end to end, but the regex stand-in cannot read
these layouts, so most steps end in "needs review". That is the safe failure, not a result.
