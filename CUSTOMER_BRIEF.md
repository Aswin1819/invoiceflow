# InvoiceFlow+ customer brief

**Persona.** Maya, AP lead at a 400-person distributor in Southeast Asia. Her team of 4 clerks
processes about 6,000 supplier invoices and receipts a month, from 300+ vendors, as photos and
scans in every layout. Month-end close takes 6 working days, and AP is the long pole.

**Pain.**
- Clerks key in totals and lines by hand, then compare them against the PO and the goods
  receipt in the ERP. That is about 4–6 minutes per invoice, roughly 500 clerk-hours a month.
- The template-based capture tool they bought breaks for every new vendor layout and needs IT
  to maintain it.
- What keeps Maya up at night is not slowness. It is the duplicate payment or the price creep
  nobody noticed. Last year's audit found two duplicate payments (about $18k) and recurring
  over-billing on a top-10 supplier.

**What we deliver.** Upload any receipt or invoice photo. Every amount and line item is
extracted, each one linked to the place on the page it came from. Each invoice is checked
against its PO and goods receipt. Duplicates are held. Anything uncertain or mismatched goes to
a review queue that says *why*. Everything else goes straight to the ERP, once, with a full
audit trail of who changed or approved what.

**Success metric (one number).** The **touchless rate at ≤ 0.5% auto-accepted error**: the
share of invoices that reach the ERP with no human touch, while wrong values among those stay
under 0.5%. Supporting numbers: minutes per invoice for the rest, duplicates caught, and
mismatches caught before payment.
- Pilot target: a 50% touchless rate by week 4, measured on 2 weeks of Maya's real invoices
  against her team's own keyed values.
- Where we are today: the pipeline, the checks and the review loop work end to end on 100 real
  public receipts. On a first 40-receipt run with real Claude, header fields were 99% right
  (the OCR + regex baseline: 80%), and 88% of values needed no human. 3% of the
  auto-accepted values were wrong, down from 6% after fixing one check and adding per-field
  review thresholds. Eight month-end scenarios (price creep, partial delivery, a re-sent
  duplicate, a foreign-currency invoice, a phone photo, a credit note, a 2-page PDF) run end to
  end; see docs/scenarios.md. That is still above the 0.5% target, so thresholds set from Maya's own
  corrections come before any straight-through payment. Projected
  API cost is about $0.01 per document, around $60 a month at Maya's volume.

**Scope cuts (v1).**
- Supplier, invoice number, date, currency and PO number are read, but measured only on
  synthetic invoices; payment terms are not read yet. Measuring on her data comes first.
- PNG, JPEG and PDF up to 10 pages. No email inbox ingestion.
- POs and goods receipts in the demo are **derived** from the receipts, not real ERP data. The
  pilot needs a read-only PO and goods-receipt export or API from her ERP.
- The accounting export is a mock with real idempotency semantics. The NetSuite/Xero connector
  is pilot work.
- Roles and approval limits are enforced (clerk up to IDR 25M, manager above, segregation of
  duties), with OIDC sign-in (Keycloak locally). Go-live points it at her Okta or Entra ID, with
  groups mapped to the clerk / manager / admin roles.

**Risks and mitigations.**
- *Wrong values auto-approved* → confidence is capped by checks we can verify (grounding,
  arithmetic), thresholds are set per customer from her own corrections, and we start in
  "review everything" shadow mode for 2 weeks.
- *Her vendors' layouts differ from public receipts* → we measure on her documents before any
  promise; the eval harness re-runs on any labelled set.
- *PO auto-matching picks the wrong PO* when items have the same name and price → a typed PO
  number always wins, and a weak match goes to review.
- *Data residency and privacy* → invoices go to the Claude API; confirm retention terms and the
  region with her security team before the pilot.
- *Clerk adoption* → the review screen shows the evidence box and the reason, so clerks verify
  instead of re-keying. Track their correction rate, not just ours.
