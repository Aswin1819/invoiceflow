"""Unit tests for the pure functions: money parsing, baseline, validation, matching."""

from __future__ import annotations

import pytest

from app.cord import gold_from_gt
from app.extraction.baseline import extract_baseline
from app.extraction.prompt import render_tokens, user_prompt
from app.extraction.schema import Extraction
from app.extraction.validate import check
from app.matching import InvoiceLine, find_po, three_way_match
from app.money import fmt, parse_amount, parse_quantity
from app.ocr import tokens_from_cord

from .conftest import load_doc, oracle_reply


# --- money -----------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("75.000", 75000),
        ("Rp. 91,000", 91000),
        ("1.591.600", 1591600),
        ("25,000.50", 25000.5),
        ("12,5", 12.5),
        ("(0)", 0),
        ("-60.000", -60000),
        ("abc", None),
        (None, None),
        ("100", 100),
    ],
)
def test_parse_amount(text, expected):
    assert parse_amount(text) == expected


def test_parse_quantity_and_fmt():
    assert parse_quantity("x2") == 2
    assert parse_quantity("2.00") == 2
    assert fmt(45500.0) == "45500"
    assert fmt(12.5) == "12.5"


# --- prompt / leakage ----------------------------------------------------------
def test_prompt_never_contains_ground_truth_labels():
    doc = load_doc("cord-test-034")
    prompt = user_prompt(tokens_from_cord(doc))
    for t in doc["tokens"]:
        assert t["category"] not in prompt  # e.g. "menu.nm", "total.total_price"
    assert "[15]Total [16]93.500" in prompt


def test_tokens_grouped_by_printed_line():
    rows = render_tokens(tokens_from_cord(load_doc("cord-test-034"))).splitlines()
    assert rows[0].startswith("[0]Ash [1]Chick")
    assert rows[-1] == "[19]Kembali [20]6.500"


# --- baseline --------------------------------------------------------------
def test_baseline_reads_simple_receipt():
    ex = extract_baseline(tokens_from_cord(load_doc("cord-test-034")))
    assert parse_amount(ex.total.value) == 93500
    assert parse_amount(ex.subtotal.value) == 85000
    assert parse_amount(ex.tax.value) == 8500
    assert [parse_amount(l.amount) for l in ex.line_items] == [75000, 10000]


# --- validation / calibrated confidence -----------------------------------------
def _checked(reply):
    doc = load_doc("cord-test-034")
    return check(Extraction.model_validate(reply), tokens_from_cord(doc), threshold=0.85)[:2]


def test_consistent_extraction_is_auto_accepted():
    fields, lines = _checked(oracle_reply(load_doc("cord-test-034"), confidence=0.9))
    f = {x.name: x for x in fields}
    assert f["total"].value == "93500" and not f["total"].needs_review
    assert f["total"].confidence >= 0.95  # lifted by the arithmetic check
    assert f["total"].source["bbox"] and f["total"].source["text"] == "93.500"
    assert all(not l.needs_review for l in lines)


def test_value_not_in_cited_text_is_capped():
    reply = oracle_reply(load_doc("cord-test-034"))
    reply["total"]["value"] = "39.500"  # misread, but still cites the 93.500 token
    f = {x.name: x for x in _checked(reply)[0]}
    assert f["total"].needs_review
    assert "value not found in the cited text" in f["total"].reasons


def test_missing_citation_is_capped():
    reply = oracle_reply(load_doc("cord-test-034"))
    reply["tax"]["source_token_ids"] = []
    f = {x.name: x for x in _checked(reply)[0]}
    assert f["tax"].confidence <= 0.6 and f["tax"].needs_review


def test_lines_not_summing_to_subtotal_flag_everything_involved():
    reply = oracle_reply(load_doc("cord-test-034"))
    reply["line_items"].pop()  # model missed a line
    fields, lines = _checked(reply)
    f = {x.name: x for x in fields}
    assert f["subtotal"].needs_review
    assert any("sum to" in r for r in f["subtotal"].reasons)
    assert all(l.needs_review for l in lines)


# --- 3-way matching ----------------------------------------------------------
PO = {
    "po_number": "PO-1",
    "vendor": "Toko A",
    "gr_number": "GR-1",
    "lines": [
        {"description": "Nasi Goreng", "quantity": 2, "unit_price": 20000},
        {"description": "Es Teh", "quantity": 1, "unit_price": 5000},
    ],
    "gr_lines": [{"description": "Nasi Goreng", "received_qty": 2}, {"description": "Es Teh", "received_qty": 1}],
}


def test_clean_match():
    lines = [InvoiceLine("NASI GORENG", 2, None, 40000), InvoiceLine("es teh", 1, None, 5000)]
    assert three_way_match(lines, PO, 0.01)["status"] == "matched"


def test_price_mismatch_and_over_receipt_and_not_on_po():
    lines = [
        InvoiceLine("Nasi Goreng", 2, None, 44000),
        InvoiceLine("Es Teh", 3, None, 15000),
        InvoiceLine("Kerupuk", 1, None, 2000),
    ]
    m = three_way_match(lines, PO, 0.01)
    assert m["status"] == "mismatch"
    assert [l["status"] for l in m["lines"]] == ["price_mismatch", "qty_over_received", "not_on_po"]


def test_duplicate_item_names_use_positional_goods_receipt():
    po = {
        **PO,
        "lines": [
            {"description": "Kopi", "quantity": 1, "unit_price": 19000},
            {"description": "Kopi", "quantity": 2, "unit_price": 19000},
        ],
        "gr_lines": [{"description": "Kopi", "received_qty": 1}, {"description": "Kopi", "received_qty": 1}],
    }
    m = three_way_match([InvoiceLine("Kopi", 1, None, 19000), InvoiceLine("Kopi", 2, None, 38000)], po, 0.01)
    assert [l["status"] for l in m["lines"]] == ["ok", "qty_over_received"]


def test_find_po_prefers_matching_prices():
    other = {**PO, "po_number": "PO-2", "lines": [{**l, "unit_price": l["unit_price"] * 2} for l in PO["lines"]]}
    lines = [InvoiceLine("Nasi Goreng", 2, None, 40000), InvoiceLine("Es Teh", 1, None, 5000)]
    po, score = find_po(lines, [other, PO])
    assert po["po_number"] == "PO-1" and score == 1.0
    assert find_po([InvoiceLine("Bensin", 1, None, 9)], [PO])[0] is None


def test_gold_normaliser_handles_single_item_dict():
    gold = gold_from_gt(
        {
            "menu": {"nm": "X", "cnt": "2", "price": "60.000"},
            "sub_total": {"discount_price": "-60.000"},
            "total": {"total_price": "Rp 60.000"},
        }
    )
    assert gold["line_items"] == [{"description": "X", "quantity": 2.0, "unit_price": None, "amount": 60000.0}]
    assert gold["discount"] == "-60000" and gold["total"] == "60000" and gold["tax"] is None
