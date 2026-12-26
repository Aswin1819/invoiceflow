"""Regression tests for problems found in the Phase 2 code review."""

from __future__ import annotations

from app.extraction.llm import AnthropicClient, ExtractionError
from app.money import parse_amount, parse_quantity

from .conftest import load_doc, oracle_reply
from .test_api import ingest


def test_invoice_without_line_items_is_never_auto_approved(make_client):
    reply = oracle_reply(load_doc("cord-test-034"))
    reply["line_items"] = []
    client, _ = make_client({"cord-test-034": reply})
    doc = ingest(client, "cord-test-034", po="PO-2026-1034")
    assert doc["match"]["status"] == "mismatch"
    assert doc["status"] != "approved"
    assert any("no line items" in i for i in doc["match"]["issues"])


def test_reopened_auto_approval_no_longer_counts_as_straight_through(make_client):
    client, _ = make_client({"cord-test-034": oracle_reply(load_doc("cord-test-034"))})
    doc = ingest(client, "cord-test-034")
    assert doc["status"] == "approved"
    assert client.get("/api/stats").json()["straight_through_rate"] == 1.0

    # A human edit re-opens it: it is no longer a no-touch approval.
    client.patch(f"/api/documents/{doc['id']}/line-items/0", json={"description": "renamed", "reviewer": "ap-clerk"})
    client.post(f"/api/documents/{doc['id']}/reject", json={"reviewer": "ap-clerk", "reason": "test"})
    assert client.get("/api/stats").json()["straight_through_rate"] == 0.0


def test_upload_checks_the_bytes_not_the_declared_type(make_client):
    client, _ = make_client()
    r = client.post("/api/documents", files={"file": ("evil.png", b"<script>alert(1)</script>", "image/png")})
    assert r.status_code == 415


def test_non_finite_numbers_are_not_amounts():
    assert parse_amount(float("nan")) is None
    assert parse_amount(float("inf")) is None
    assert parse_amount("9" * 400) is None
    assert parse_quantity(float("inf")) is None
    assert parse_amount("45.500") == 45500.0


def test_unparseable_line_edit_is_refused(make_client):
    client, _ = make_client()
    doc = ingest(client, "cord-test-091")
    r = client.patch(f"/api/documents/{doc['id']}/line-items/0", json={"quantity": "lots", "reviewer": "ap-clerk"})
    assert r.status_code == 400


def test_anthropic_reply_without_text_block_is_an_extraction_error():
    class Block:
        type = "thinking"

    class Resp:
        stop_reason = "end_turn"
        content = [Block()]

    client = AnthropicClient.__new__(AnthropicClient)
    client.client = type("C", (), {"messages": type("M", (), {"create": staticmethod(lambda **_: Resp())})()})()
    client.build_request = lambda *a, **k: {}
    try:
        client.extract(None, None, "image/png")
    except ExtractionError as e:
        assert "no text block" in str(e)
    else:
        raise AssertionError("expected ExtractionError")
