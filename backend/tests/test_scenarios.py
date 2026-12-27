"""Regression tests for the real-world scenario pass (docs/scenarios.md, docs/edge-cases.md).

Each test pins one behaviour that was wrong or missing before. Invoices are built in
memory: `Synth` makes OCR tokens for every value and an LLM reply that cites them,
so the whole pipeline (grounding, arithmetic, duplicates, match, routing, approval)
runs exactly as it does for a real upload.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.extraction.llm import FakeLLMClient
from app.extraction.schema import HEADER_FIELDS, TEXT_FIELDS
from app.main import create_app
from app.matching import InvoiceLine, three_way_match
from app.money import adds_up, within_tolerance
from app.ocr import OcrDocument, Token, group_lines

from .tokens import as_user, key_for

ROOT = Path(__file__).resolve().parents[2]
CLERK, MANAGER = "clara", "mona"

PO_SEGAR = {
    "po_number": "PO-T-1",
    "vendor": "PT Segar Pangan Nusantara",
    "currency": "IDR",
    "lines": [
        {"description": "Chicken breast", "quantity": 50, "unit_price": 58000},
        {"description": "Shallots", "quantity": 20, "unit_price": 40000},
    ],
    "gr_number": "GR-T-1",
    "gr_lines": [
        {"description": "Chicken breast", "received_qty": 50},
        {"description": "Shallots", "received_qty": 20},
    ],
}
PO_BOXES = {
    "po_number": "PO-T-2",
    "vendor": "CV Kemasan Prima",
    "currency": "IDR",
    "lines": [{"description": "Takeaway box", "quantity": 500, "unit_price": 1800}],
    "gr_number": "GR-T-2",
    "gr_lines": [{"description": "Takeaway box", "received_qty": 300}],
}
PO_SGD = {
    "po_number": "PO-T-3",
    "vendor": "Lumen Kitchen Equipment Pte Ltd",
    "currency": "SGD",
    "lines": [{"description": "Combi oven service kit", "quantity": 1, "unit_price": 4500}],
    "gr_number": "GR-T-3",
    "gr_lines": [{"description": "Combi oven service kit", "received_qty": 1}],
}


class Synth:
    """An API client plus a way to 'upload' an invoice described as data."""

    def __init__(self, settings):
        self.replies: dict[str, dict] = {}
        self.docs: dict[str, OcrDocument] = {}
        self.llm = FakeLLMClient(lambda doc: self.replies[doc.tokens[0].text])
        app = create_app(settings, llm=self.llm, key_for=key_for)
        app.state.svc.ocr = self  # stands in for OcrService: sha -> tokens
        self.client = TestClient(app, headers=as_user(CLERK))
        self.n = 0

    def ocr(self, image_bytes: bytes, sha256: str) -> OcrDocument | None:
        return self.docs.get(sha256)

    def doc_id_for(self, sha256: str) -> None:
        return None

    def upload(self, fields: dict, lines: list[tuple], po: str | None = None, conf: float = 0.97) -> dict:
        from app.ocr import sha256_bytes

        self.n += 1
        tag = f"DOC{self.n}"
        tokens: list[Token] = []

        def tok(text: str) -> int:
            tokens.append(
                Token(
                    id=len(tokens),
                    text=text,
                    bbox=(0, 20.0 * len(tokens), 300, 20.0 * len(tokens) + 15),
                    line=len(tokens),
                )
            )
            return len(tokens) - 1

        tok(tag)  # first token identifies the document for the fake LLM
        reply: dict = {}
        for name in TEXT_FIELDS + HEADER_FIELDS:
            v = fields.get(name)
            ids = [tok(v)] if v is not None and name != "document_type" else []
            c = 0.8 if name == "invoice_date" else conf
            reply[name] = {"value": v, "confidence": c if v is not None else 1.0, "source_token_ids": ids}
        reply["line_items"] = []
        for desc, qty, price, amount in lines:
            ids = [tok(desc), tok(str(qty)), tok(price), tok(amount)]
            reply["line_items"].append(
                {
                    "description": desc,
                    "quantity": str(qty),
                    "unit_price": price,
                    "amount": amount,
                    "confidence": conf,
                    "source_token_ids": [ids[0], ids[3]],
                }
            )
        buf = io.BytesIO()
        Image.new("RGB", (100 + self.n, 140), "white").save(buf, "PNG")
        data = buf.getvalue()
        self.docs[sha256_bytes(data)] = OcrDocument(width=400, height=2000, tokens=tokens, engine="stub")
        self.replies[tag] = reply
        r = self.client.post(
            "/api/documents", files={"file": (f"{tag}.png", data, "image/png")}, data={"po_number": po} if po else {}
        )
        assert r.status_code == 200, r.text
        return r.json()

    def sync(self, *pos: dict) -> dict:
        r = self.client.post("/api/purchase-orders", json=list(pos), headers=as_user("adam"))
        assert r.status_code == 200, r.text
        return r.json()

    def act(self, doc: dict, action: str, user: str = CLERK, **body) -> object:
        return self.client.post(f"/api/documents/{doc['id']}/{action}", json=body, headers=as_user(user))


@pytest.fixture
def synth(settings) -> Synth:
    return Synth(settings)


def segar(number="INV/SPN/1187", chicken="58.000", supplier="PT Segar Pangan Nusantara", po="PO-T-1") -> tuple:
    amount = f"{int(chicken.replace('.', '')) * 50:,}".replace(",", ".")
    total = f"{int(amount.replace('.', '')) + 800000:,}".replace(",", ".")
    fields = {
        "document_type": "invoice",
        "supplier_name": supplier,
        "invoice_number": number,
        "currency": "IDR",
        "po_reference": po,
        "subtotal": total,
        "total": total,
    }
    return fields, [("Chicken breast", 50, chicken, amount), ("Shallots", 20, "40.000", "800.000")]


# --- matching and money ------------------------------------------------------------
def test_price_tolerance_is_a_share_of_the_po_price_and_the_limit_itself_passes():
    assert within_tolerance(40400, 40000, 0.01, "IDR")  # exactly 1%
    assert not within_tolerance(40401, 40000, 0.01, "IDR")  # used to pass: 1% was taken of the invoice price
    assert within_tolerance(10.10, 10.00, 0.01, "SGD")
    assert not within_tolerance(10.11, 10.00, 0.01, "SGD")  # used to pass: a flat 1.00 of slack in any currency
    po = {
        "po_number": "P",
        "lines": [{"description": "Shallots", "quantity": 20, "unit_price": 40000}],
        "gr_lines": [{"description": "Shallots", "received_qty": 20}],
    }
    assert three_way_match([InvoiceLine("Shallots", 20, 40400, None)], po, 0.01)["status"] == "matched"
    assert three_way_match([InvoiceLine("Shallots", 20, 40401, None)], po, 0.01)["status"] == "mismatch"


def test_totals_must_add_up_to_rounding_not_to_one_percent():
    assert adds_up(680339, 680500, "IDR")  # rupiah rounding seen on a real receipt
    assert not adds_up(100_000_000, 100_500_000, "IDR")  # a 0.5% error used to be accepted
    assert adds_up(4904.98, 4905.00, "SGD") and not adds_up(4900.00, 4905.00, "SGD")


def test_inflated_total_is_flagged_for_review(synth):
    synth.sync(PO_SEGAR)
    f, lines = segar()
    f["total"] = "3.719.000"  # 0.5% more than subtotal 3.700.000 with no tax line
    doc = synth.upload(f, lines)
    total = next(x for x in doc["fields"] if x["name"] == "total")
    assert total["needs_review"] and doc["status"] == "needs_review"


# --- the clean path ----------------------------------------------------------------
def test_clean_invoice_on_a_synced_po_uses_the_printed_po_and_auto_approves(synth):
    assert synth.sync(PO_SEGAR)["created"] == 1
    doc = synth.upload(*segar())
    assert doc["status"] == "approved" and doc["approved_by"] == "auto"
    po = next(x for x in doc["fields"] if x["name"] == "po_number")
    assert po["value"] == "PO-T-1" and po["reasons"] == ["printed on the invoice"]
    assert doc["supplier_name"] == "PT Segar Pangan Nusantara" and doc["invoice_number"] == "INV/SPN/1187"


def test_printed_po_that_does_not_exist_is_flagged(synth):
    synth.sync(PO_SEGAR)
    doc = synth.upload(*segar(po="PO-T-999"))
    po = next(x for x in doc["fields"] if x["name"] == "po_number")
    assert po["value"] == "PO-T-1" and po["needs_review"]
    assert "printed PO PO-T-999 does not exist" in po["reasons"]


# --- duplicates ----------------------------------------------------------------------
def test_same_number_from_the_same_supplier_is_a_duplicate(synth):
    synth.sync(PO_SEGAR)
    first = synth.upload(*segar())
    again = synth.upload(*segar(number="INV-SPN-1187", chicken="57.900"))  # different amounts, same number
    assert again["status"] == "duplicate" and again["duplicate_of"] == first["id"]


def test_same_number_from_another_supplier_is_not_a_duplicate(synth):
    synth.sync(PO_SEGAR)
    synth.upload(*segar(number="INV-0912"))
    other = synth.upload(*segar(number="INV-0912", supplier="CV Sumber Es Kristal", chicken="57.000"))
    assert other["status"] != "duplicate"
    assert any(
        "different supplier" in e["detail"] for e in synth.client.get(f"/api/documents/{other['id']}").json()["events"]
    )


def test_resent_bill_with_a_new_number_is_a_duplicate_and_says_why(synth):
    synth.sync(PO_SEGAR)
    first = synth.upload(*segar(number="INV-0912"))
    resent = synth.upload(*segar(number="INV-0927"))
    assert resent["status"] == "duplicate" and resent["duplicate_of"] == first["id"]
    detail = synth.client.get(f"/api/documents/{resent['id']}").json()
    assert "INV-0912" in detail["duplicate"]["reason"] and "INV-0927" in detail["duplicate"]["reason"]


def test_same_amounts_from_different_suppliers_are_not_duplicates(synth):
    synth.sync(PO_SEGAR)
    synth.upload(*segar(number="A-1"))
    other = synth.upload(*segar(number="B-7", supplier="PT Lain Sekali"))
    assert other["status"] != "duplicate"


def test_a_full_credit_note_is_not_the_twin_of_its_invoice(synth):
    synth.sync(PO_SEGAR)
    synth.upload(*segar(number="INV-1"))
    f, lines = segar(number="CN-1", po=None)
    f["document_type"] = "credit_note"
    credit = synth.upload(f, lines)
    assert credit["status"] != "duplicate"


# --- credit notes --------------------------------------------------------------------
def test_credit_note_is_never_paid_and_exports_as_a_vendor_credit(synth):
    f = {
        "document_type": "credit_note",
        "supplier_name": "PT Segar Pangan Nusantara",
        "invoice_number": "CN/31",
        "currency": "IDR",
        "subtotal": "-200.000",
        "total": "-200.000",
    }
    doc = synth.upload(f, [("Price correction chicken", 50, "-4.000", "-200.000")])
    assert doc["status"] == "exception" and doc["match"]["status"] == "credit_note"
    total = next(x for x in doc["fields"] if x["name"] == "total")
    assert total["value"] == "200000" and not total["needs_review"]  # negative print taken as a positive credit
    ok = synth.act(doc, "approve", user=CLERK)
    assert ok.status_code == 200, ok.text
    synth.client.post("/api/exports", json={})
    bill = synth.client.get("/mock-erp/bills").json()[0]["payload"]
    assert bill["type"] == "vendor_credit" and bill["total"] == "200000"


def test_something_that_is_not_a_bill_goes_to_a_human(synth):
    doc = synth.upload({"document_type": "other", "supplier_name": "Menu of the day"}, [])
    dt = next(x for x in doc["fields"] if x["name"] == "document_type")
    assert doc["status"] == "needs_review" and dt["needs_review"]


# --- partial deliveries ---------------------------------------------------------------
def test_two_partial_invoices_cannot_bill_more_than_was_received(synth):
    synth.sync(PO_BOXES)
    box = lambda n, q: synth.upload(  # noqa: E731
        {
            "document_type": "invoice",
            "supplier_name": "CV Kemasan Prima",
            "invoice_number": n,
            "currency": "IDR",
            "po_reference": "PO-T-2",
            "subtotal": f"{q * 1800:,}".replace(",", "."),
            "total": f"{q * 1800:,}".replace(",", "."),
        },
        [("Takeaway box", q, "1.800", f"{q * 1800:,}".replace(",", "."))],
    )
    first = box("KP-1", 300)
    assert first["status"] == "approved"
    rest = box("KP-2", 200)  # each alone is <= 300 received, together 500 > 300
    assert rest["status"] == "exception"
    assert "already billed" in " ".join(rest["match"]["issues"])
    # The second goods receipt arrives through the ERP sync: the waiting invoice is re-checked.
    late = {**PO_BOXES, "gr_lines": [{"description": "Takeaway box", "received_qty": 500}]}
    assert rest["id"] in synth.sync(late)["rechecked"]
    assert synth.client.get(f"/api/documents/{rest['id']}").json()["status"] == "approved"


# --- currency, limits and roles ----------------------------------------------------------
def sgd_invoice(currency="SGD") -> tuple:
    return (
        {
            "document_type": "invoice",
            "supplier_name": "Lumen Kitchen Equipment Pte Ltd",
            "invoice_number": "LKE-1",
            "currency": currency,
            "po_reference": "PO-T-3",
            "subtotal": "4,500.00",
            "tax": "405.00",
            "total": "4,905.00",
        },
        [("Combi oven service kit", 1, "4,500.00", "4,500.00")],
    )


def test_foreign_invoice_above_the_limit_waits_for_a_manager(synth):
    synth.sync(PO_SGD)
    doc = synth.upload(*sgd_invoice())
    assert doc["currency"] == "SGD" and doc["status"] == "pending_approval"  # 4,905 SGD = IDR 58.9M > 25M
    r = synth.act(doc, "approve", user=CLERK)
    assert r.status_code == 403 and "approval limit" in r.json()["detail"]
    assert synth.act(doc, "approve", user=MANAGER).json()["status"] == "approved"


def test_invoice_in_another_currency_than_its_po_is_an_exception(synth):
    synth.sync(PO_SGD)
    doc = synth.upload(*sgd_invoice(currency="USD"))
    assert doc["status"] == "exception"
    assert "invoice is in USD but PO-T-3 is in SGD" in doc["match"]["issues"]


def test_only_a_manager_overrides_and_never_on_their_own_edits(synth):
    synth.sync(PO_SEGAR)
    doc = synth.upload(*segar(chicken="62.000"))  # +6.9%: price mismatch
    assert doc["status"] == "exception"
    r = synth.act(doc, "approve", user=CLERK, override_reason="agreed")
    assert r.status_code == 403
    # The manager edits the invoice, then tries to sign off its exception: not allowed.
    synth.client.patch(
        f"/api/documents/{doc['id']}/fields/invoice_date", json={"value": "03 Dec"}, headers=as_user(MANAGER)
    )
    r = synth.act(doc, "approve", user=MANAGER, override_reason="agreed")
    assert r.status_code == 403 and "segregation of duties" in r.json()["detail"]
    # A second manager, who did not touch it, may.
    assert synth.act(doc, "approve", user="milan", override_reason="agreed").json()["status"] == "approved"


def test_an_account_without_an_invoiceflow_role_cannot_act(synth):
    synth.sync(PO_SEGAR)
    doc = synth.upload(*segar(chicken="62.000"))
    assert synth.act(doc, "reject", user="mallory", reason="x").status_code == 403  # no realm role
    me = synth.client.get("/api/me").json()
    assert me["id"] == CLERK and me["role"] == "clerk" and me["approval_limit"] == 25_000_000


# --- concurrent reviewers ------------------------------------------------------------
def test_a_save_from_a_stale_screen_is_refused(synth):
    synth.sync(PO_SGD)
    doc = synth.upload(*sgd_invoice())
    seen = doc["version"]  # both reviewers open the invoice
    assert synth.act(doc, "approve", user=MANAGER, expected_version=seen).status_code == 200
    r = synth.client.patch(f"/api/documents/{doc['id']}/fields/total", json={"value": "4905", "expected_version": seen})
    assert r.status_code == 409 and "reload" in r.json()["detail"]
    r = synth.act(doc, "reject", user=CLERK, reason="dup", expected_version=seen)
    assert r.status_code == 409
    assert synth.client.get(f"/api/documents/{doc['id']}").json()["status"] == "approved"


def test_every_human_action_bumps_the_version(synth):
    synth.sync(PO_SEGAR)
    doc = synth.upload(*segar(chicken="62.000"))
    v0 = doc["version"]
    r = synth.client.patch(f"/api/documents/{doc['id']}/fields/invoice_date", json={"value": "3 Dec"})
    assert r.json()["version"] > v0  # only a child row changed, yet the version moved


# --- uploads ------------------------------------------------------------------------
def _pdf(pages: int) -> bytes:
    ims = [Image.new("RGB", (300, 420), "white") for _ in range(pages)]
    buf = io.BytesIO()
    ims[0].save(buf, "PDF", save_all=True, append_images=ims[1:], resolution=72)
    return buf.getvalue()


def test_multi_page_pdf_is_stacked_into_one_image(make_client):
    pytest.importorskip("pypdfium2")
    client, _ = make_client()
    r = client.post("/api/documents", files={"file": ("two.pdf", _pdf(2), "application/pdf")})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["height"] > 1.9 * doc["width"]  # two portrait pages, one above the other
    assert any(e["kind"] == "pages" for e in doc["events"])


def test_pdf_with_too_many_pages_is_refused(make_client):
    pytest.importorskip("pypdfium2")
    client, _ = make_client()
    r = client.post("/api/documents", files={"file": ("long.pdf", _pdf(11), "application/pdf")})
    assert r.status_code == 413


def test_broken_pdf_is_refused_cleanly(make_client):
    client, _ = make_client()
    r = client.post("/api/documents", files={"file": ("x.pdf", b"%PDF-1.4 not really", "application/pdf")})
    assert r.status_code == 415


def test_image_with_too_many_pixels_is_refused(make_client):
    client, _ = make_client()
    buf = io.BytesIO()
    Image.new("1", (8000, 6000)).save(buf, "PNG")  # 48 MP, a few kB on disk
    r = client.post("/api/documents", files={"file": ("big.png", buf.getvalue(), "image/png")})
    assert r.status_code == 413 and "megapixels" in r.json()["detail"]


# --- OCR and storage -------------------------------------------------------------------
def test_lines_are_grouped_by_vertical_centre():
    toks = group_lines(
        [((300, 102, 400, 122), "Rp 5.000"), ((10, 100, 120, 120), "Total"), ((10, 140, 90, 160), "Tax")]
    )
    assert [(t.text, t.line) for t in toks] == [("Total", 0), ("Rp 5.000", 0), ("Tax", 1)]


def test_tilted_rows_keep_each_description_with_its_own_amount():
    # Found on the S6 phone photo: the page rises 0.04 px per px, so "Carrots" on the left
    # sat level with the row below's amount on the right and was paired with it.
    slope = 0.04
    rows = [("Carrots", "Rp480.000"), ("Cabbage", "Rp240.000"), ("Spring onion", "Rp280.000")]
    boxes = []
    for i, (name, amount) in enumerate(rows):
        y = 300 + 26 * i
        boxes.append(((90, y + slope * 90, 260, y + 20 + slope * 260), name))
        boxes.append(((600, y + slope * 600, 720, y + 20 + slope * 720), amount))

    def rows_of(toks):
        by_line = {}
        for t in toks:
            by_line.setdefault(t.line, []).append(t.text)
        return sorted(by_line.values())

    assert rows_of(group_lines(boxes)) != sorted([n, a] for n, a in rows)  # the old behaviour
    assert rows_of(group_lines(boxes, slope)) == sorted([n, a] for n, a in rows)


def test_local_ocr_keeps_rows_together_on_the_phone_photo():
    pytest.importorskip("rapidocr_onnxruntime")
    from app.ocr import RapidOcrEngine

    doc = RapidOcrEngine().ocr((ROOT / "scenarios" / "invoices" / "s6-segar-photo.jpg").read_bytes())
    rows = [" ".join(t.text for t in line) for line in doc.lines()]
    carrots = next(r for r in rows if "arrot" in r or "artol" in r)
    assert "480" in carrots and "240" not in carrots


def test_local_ocr_reads_a_scenario_invoice():
    pytest.importorskip("rapidocr_onnxruntime")
    from app.ocr import RapidOcrEngine

    doc = RapidOcrEngine().ocr((ROOT / "scenarios" / "invoices" / "s2-segar-price.png").read_bytes())
    text = " ".join(t.text for t in doc.tokens)
    assert "INV/SPN/2026/1187" in text and "5.483.000" in text


def test_old_database_gets_the_new_columns(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    from app.db import init_db

    engine = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE purchase_orders (po_number VARCHAR(64) PRIMARY KEY, vendor VARCHAR(255))"))
    init_db(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("purchase_orders")}
    assert {"currency", "lines", "gr_lines"} <= cols


# --- found by the real-Claude scenario run -------------------------------------------------
def test_ocr_that_drops_spaces_still_matches_the_po_line():
    from app.matching import similarity

    assert similarity("Takeawaybox750ml", "Takeaway box 750 ml") == 1.0
    assert similarity("Takeaway box 750ml (pcs)", "Takeaway box 750 ml") == 1.0  # Claude added the unit
    po = {
        "po_number": "P",
        "lines": [{"description": "Takeaway box 750 ml", "quantity": 200, "unit_price": 1800}],
        "gr_lines": [{"description": "Takeaway box 750 ml", "received_qty": 200}],
    }
    assert three_way_match([InvoiceLine("Takeawaybox750ml", 200, 1800, None)], po, 0.01)["status"] == "matched"


def test_tax_printed_as_exempt_is_a_grounded_zero(synth):
    synth.sync(PO_SEGAR)
    f, lines = segar()
    f["tax"] = "exempt"
    doc = synth.upload(f, lines)
    tax = next(x for x in doc["fields"] if x["name"] == "tax")
    assert tax["value"] == "0" and not tax["needs_review"] and doc["status"] == "approved"


def test_a_cautious_date_read_does_not_hold_a_clean_invoice(synth):
    # Claude gives about 0.8 when OCR glues "02Dec": the date is right, and a wrong date
    # moves a due date, not the amount. Dates use a 0.75 threshold (DECISIONS.md D20).
    synth.sync(PO_SEGAR)
    f, lines = segar()
    f["invoice_date"] = "02Dec 2026"
    doc = synth.upload(f, lines)
    date = next(x for x in doc["fields"] if x["name"] == "invoice_date")
    assert date["value"] == "02Dec 2026" and not date["needs_review"]
