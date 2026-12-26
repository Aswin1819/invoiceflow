"""End-to-end tests through the HTTP API: ingest -> route -> review -> approve -> export."""

from __future__ import annotations

import io
import json

from PIL import Image

from app.extraction.llm import ExtractionError, LLMResult, ReplayClient

from .conftest import load_doc, oracle_reply


def ingest(client, sample_id, po=None):
    r = client.post("/api/documents/from-sample", json={"sample_id": sample_id, "po_number": po})
    assert r.status_code == 200, r.text
    return r.json()


def test_health_and_samples(make_client):
    client, _ = make_client()
    assert client.get("/api/health").json()["llm"] == "fake"
    samples = client.get("/api/samples").json()
    assert [s["sample_id"] for s in samples] == ["cord-test-034", "cord-test-063", "cord-test-091"]
    assert client.get(samples[0]["image_url"]).status_code == 200


def test_confident_clean_invoice_goes_straight_through_and_exports(make_client):
    client, _ = make_client({"cord-test-034": oracle_reply(load_doc("cord-test-034"))})
    doc = ingest(client, "cord-test-034")
    assert doc["status"] == "approved", doc["events"]
    assert doc["match"]["status"] == "matched" and doc["po_number"] == "PO-2026-1034"
    total = next(f for f in doc["fields"] if f["name"] == "total")
    assert total["value"] == "93500" and total["source"]["bbox"] is not None
    assert client.get("/api/stats").json()["straight_through_rate"] == 1.0

    batch = client.post("/api/exports", json={}).json()
    assert batch["documents"] == [doc["id"]]
    bills = client.get("/mock-erp/bills").json()
    assert bills[0]["payload"]["total"] == "93500"
    assert client.get(f"/api/documents/{doc['id']}").json()["status"] == "exported"
    # Re-running the export books nothing new.
    assert client.post("/api/exports", json={}).json()["documents"] == []
    assert len(client.get("/mock-erp/bills").json()) == 1


def test_same_file_twice_is_flagged_duplicate(make_client):
    client, _ = make_client({"cord-test-034": oracle_reply(load_doc("cord-test-034"))})
    first = ingest(client, "cord-test-034")
    second = ingest(client, "cord-test-034")
    assert second["status"] == "duplicate" and second["duplicate"]["duplicate_of"] == first["id"]
    assert [d["id"] for d in client.get("/api/review-queue").json()] == [second["id"]]
    r = client.post(f"/api/documents/{second['id']}/approve", json={"reviewer": "ap-clerk"})
    assert r.status_code == 409


def test_low_confidence_goes_to_review_then_correction_releases_it(make_client):
    reply = oracle_reply(load_doc("cord-test-034"))
    reply["total"]["value"] = "39.500"  # misread
    client, _ = make_client({"cord-test-034": reply})
    doc = ingest(client, "cord-test-034")
    assert doc["status"] == "needs_review"
    assert [d["id"] for d in client.get("/api/review-queue").json()] == [doc["id"]]

    r = client.patch(f"/api/documents/{doc['id']}/fields/total", json={"value": "93.500", "reviewer": "ap-clerk"})
    doc = r.json()
    total = next(f for f in doc["fields"] if f["name"] == "total")
    assert total["corrected"] and total["original_value"] == "39500" and total["value"] == "93500"
    assert doc["status"] == "approved"  # nothing else needed review, match is clean
    corr = client.get("/api/corrections").json()
    assert corr[0]["field"] == "total" and corr[0]["reviewer"] == "ap-clerk"


def test_price_mismatch_is_an_exception_needing_override(make_client):
    client, _ = make_client({"cord-test-063": oracle_reply(load_doc("cord-test-063"))})
    doc = ingest(client, "cord-test-063")
    assert doc["status"] == "exception", doc["match"]
    assert any(l["status"] == "price_mismatch" for l in doc["match"]["lines"])
    url = f"/api/documents/{doc['id']}/approve"
    assert client.post(url, json={"reviewer": "finance-manager"}).status_code == 409
    ok = client.post(url, json={"reviewer": "finance-manager", "override_reason": "vendor confirmed new price"})
    assert ok.json()["status"] == "approved" and ok.json()["match"]["status"] == "mismatch"


def test_supplied_po_number_is_used_and_unknown_po_is_reported(make_client):
    client, _ = make_client({"cord-test-034": oracle_reply(load_doc("cord-test-034"))})
    doc = ingest(client, "cord-test-034", po="PO-DOES-NOT-EXIST")
    assert doc["status"] == "exception" and doc["match"]["status"] == "no_po"
    po = next(f for f in doc["fields"] if f["name"] == "po_number")
    assert po["reasons"] == ["PO-DOES-NOT-EXIST does not exist"]
    doc = client.patch(f"/api/documents/{doc['id']}/fields/po_number", json={"value": "PO-2026-1034"}).json()
    assert doc["status"] == "approved"


def test_line_item_correction_is_logged(make_client):
    reply = oracle_reply(load_doc("cord-test-034"))
    reply["line_items"][1]["amount"] = "1.000"  # wrong amount, not in cited text
    client, _ = make_client({"cord-test-034": reply})
    doc = ingest(client, "cord-test-034")
    assert doc["status"] == "needs_review"
    doc = client.patch(
        f"/api/documents/{doc['id']}/line-items/1", json={"amount": "10.000", "reviewer": "ap-clerk"}
    ).json()
    assert doc["line_items"][1]["amount"] == 10000 and doc["line_items"][1]["corrected"]
    assert client.get("/api/corrections").json()[0]["field"] == "line_items[1].amount"


def test_extraction_failure_fails_safe_to_review(make_client):
    client, _ = make_client({"cord-test-091": ExtractionError("no usable output (stop_reason=refusal)")})
    doc = ingest(client, "cord-test-091")
    assert doc["status"] == "needs_review"
    assert any(e["kind"] == "extraction_failed" for e in doc["events"])
    assert all(f["needs_review"] for f in doc["fields"] if f["kind"] == "amount")


def test_unknown_image_upload_runs_vision_only(make_client):
    client, llm = make_client()
    buf = io.BytesIO()
    Image.new("RGB", (40, 60), "white").save(buf, "PNG")
    r = client.post("/api/documents", files={"file": ("blank.png", buf.getvalue(), "image/png")})
    assert r.status_code == 200
    doc = r.json()
    assert llm.seen[-1] is None  # no OCR was passed
    assert doc["status"] == "needs_review" and doc["width"] == 40


def test_upload_rejects_non_images(make_client):
    client, _ = make_client()
    r = client.post("/api/documents", files={"file": ("x.pdf", b"%PDF", "application/pdf")})
    assert r.status_code == 415


def test_reject_and_cannot_edit_after(make_client):
    client, _ = make_client()
    doc = ingest(client, "cord-test-091")
    client.post(f"/api/documents/{doc['id']}/reject", json={"reviewer": "ap-clerk", "reason": "personal expense"})
    r = client.patch(f"/api/documents/{doc['id']}/fields/total", json={"value": "1"})
    assert r.status_code == 409


def test_replay_client_caches_and_replays(tmp_path):
    calls = []

    class Inner:
        name, model = "x", "claude-sonnet-5-6"

        def extract(self, doc, image, media_type):
            calls.append(1)
            return LLMResult(data={"ok": 1}, model=self.model, input_tokens=1000, output_tokens=100, latency_ms=5)

    live = ReplayClient(tmp_path, Inner(), "claude-sonnet-5-6")
    first = live.extract(None, b"img", "image/png")
    assert abs(first.cost_usd - (1000 * 2 + 100 * 10) / 1e6) < 1e-12
    replay = ReplayClient(tmp_path, None, "claude-sonnet-5-6").extract(None, b"img", "image/png")
    assert replay.cached and replay.data == {"ok": 1} and len(calls) == 1


def test_anthropic_request_shape(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    from app.extraction.llm import AnthropicClient
    from app.ocr import tokens_from_cord

    c = AnthropicClient("claude-sonnet-5-6")
    req = c.build_request(tokens_from_cord(load_doc("cord-test-034")), b"\x89PNG", "image/png")
    assert req["model"] == "claude-sonnet-5-6"
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["messages"][0]["content"][0]["type"] == "image"
    assert "[16]93.500" in req["messages"][0]["content"][1]["text"]
    json.dumps(req)  # serialisable


def test_correction_reruns_arithmetic_checks(make_client):
    client, _ = make_client({"cord-test-034": oracle_reply(load_doc("cord-test-034"))})
    doc = ingest(client, "cord-test-034")
    assert doc["status"] == "approved"
    # A reviewer "fixes" the subtotal to a number the lines no longer add up to:
    doc = client.patch(f"/api/documents/{doc['id']}/fields/subtotal", json={"value": "95.000"}).json()
    assert doc["status"] == "needs_review"
    assert all(l["needs_review"] for l in doc["line_items"])
    assert "line items do not sum to the subtotal" in doc["line_items"][0]["reasons"]
    sub = next(f for f in doc["fields"] if f["name"] == "subtotal")
    assert sub["corrected"] and not sub["needs_review"]  # the human's value is never re-flagged


def test_lines_with_nothing_to_reconcile_against_need_review(make_client):
    reply = oracle_reply(load_doc("cord-test-091"))
    for k in ["subtotal", "total"]:
        reply[k] = {"value": None, "confidence": 1.0, "source_token_ids": []}
    client, _ = make_client({"cord-test-091": reply})
    doc = ingest(client, "cord-test-091")
    assert doc["status"] == "needs_review"
    assert all("no subtotal or total" in l["reasons"][0] for l in doc["line_items"])


def test_timestamps_are_utc_labelled(make_client):
    client, _ = make_client()
    doc = ingest(client, "cord-test-091")
    again = client.get(f"/api/documents/{doc['id']}").json()  # read back from the DB
    assert all(e["at"].endswith("+00:00") for e in again["events"])
    assert again["created_at"].endswith("+00:00")
    assert again["events"][-1]["detail"].startswith("received ->")
