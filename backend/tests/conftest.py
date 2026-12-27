"""Shared test fixtures. Everything runs offline: SQLite in a temp dir, the real
CORD fixture receipts, and a scripted fake LLM."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.cord import gold_from_gt
from app.extraction.llm import FakeLLMClient
from app.main import create_app
from app.ocr import OcrDocument

from .tokens import as_user, key_for

FIXTURES = Path(__file__).parent / "fixtures"
CORD = FIXTURES / "raw" / "cord"


def load_doc(doc_id: str) -> dict:
    return json.loads((CORD / "docs" / f"{doc_id}.json").read_text("utf-8"))


def _digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def oracle_reply(doc: dict, confidence: float = 0.97) -> dict:
    """A *perfect* LLM reply built from ground truth, citing the right tokens.
    Lets tests exercise the happy path deterministically."""
    gold = gold_from_gt(doc["gt_parse"])
    toks = doc["tokens"]

    def cite(value: str | None) -> list[int]:
        if value is None:
            return []
        for i in range(len(toks) - 1, -1, -1):  # summary amounts sit low on the receipt
            if _digits(toks[i]["text"]) == _digits(value):
                return [i]
        return []

    out = {}
    for k in ["subtotal", "tax", "service_charge", "discount", "total"]:
        v = gold[k]
        out[k] = {"value": v, "confidence": confidence if v else 1.0, "source_token_ids": cite(v)}
    lines = []
    used: set[int] = set()
    for li in gold["line_items"]:
        words = set(li["description"].lower().split())
        desc_ids = [i for i, t in enumerate(toks) if t["text"].lower() in words and i not in used][: len(words)]
        amt = str(int(li["amount"]))
        amt_ids = [i for i, t in enumerate(toks) if _digits(t["text"]) == amt and i not in used][:1]
        used.update(desc_ids + amt_ids)
        lines.append(
            {
                "description": li["description"],
                "quantity": str(li["quantity"] or 1).rstrip("0").rstrip("."),
                "unit_price": None,
                "amount": amt,
                "confidence": confidence,
                "source_token_ids": desc_ids + amt_ids,
            }
        )
    out["line_items"] = lines
    return out


class ScriptedLLM(FakeLLMClient):
    """Replies per document: `replies[cord_doc_id]` -> dict, else the default fake."""

    def __init__(self, replies: dict[str, dict] | None = None):
        super().__init__()
        self.replies = replies or {}
        self.seen: list[OcrDocument | None] = []
        by_ntok = {}
        for p in (CORD / "docs").glob("*.json"):
            d = json.loads(p.read_text("utf-8"))
            by_ntok[(len(d["tokens"]), d["tokens"][0]["text"])] = d["doc_id"]
        self._index = by_ntok

        def responder(doc: OcrDocument | None) -> dict:
            self.seen.append(doc)
            if doc is not None:
                key = (len(doc.tokens), doc.tokens[0].text)
                did = self._index.get(key)
                if did in self.replies:
                    r = self.replies[did]
                    if isinstance(r, Exception):
                        raise r
                    return r
            from app.extraction.llm import _baseline_as_llm

            return _baseline_as_llm(doc)

        self.responder = responder


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Set INVOICEFLOW_TEST_DATABASE_URL (e.g. a Postgres URL) to run the whole suite
    # on that database; each test starts from empty tables.
    url = os.environ.get("INVOICEFLOW_TEST_DATABASE_URL")
    if url:
        from app.db import Base, init_db, make_engine

        engine = make_engine(url)
        init_db(engine)
        Base.metadata.drop_all(engine)
        engine.dispose()
    return Settings(
        database_url=url or f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        llm_client="fake",
        ocr_engine="none",  # tests that need the local OCR engine ask for it
        data_dir=FIXTURES,
        upload_dir=tmp_path / "uploads",
    )


@pytest.fixture
def make_client(settings):
    def _make(replies: dict | None = None) -> tuple[TestClient, ScriptedLLM]:
        llm = ScriptedLLM(replies)
        # Signed in as the AP clerk unless a test sends other headers (tokens.as_user).
        return TestClient(create_app(settings, llm=llm, key_for=key_for), headers=as_user("clara")), llm

    return _make
