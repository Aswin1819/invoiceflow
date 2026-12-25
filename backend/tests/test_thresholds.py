"""Per-field review thresholds, and lines the totals check cannot vouch for."""

from __future__ import annotations

import pytest

from app.config import _parse_thresholds
from app.extraction.schema import Extraction
from app.extraction.validate import UNCONFIRMED_LINE, Thresholds, check
from app.ocr import tokens_from_cord

from .conftest import load_doc, oracle_reply


def _checked(reply: dict, threshold: float | Thresholds = 0.85):
    doc = load_doc("cord-test-034")
    return check(Extraction.model_validate(reply), tokens_from_cord(doc), threshold)[:2]


def test_zero_amount_line_is_not_confirmed_by_the_totals_check():
    reply = oracle_reply(load_doc("cord-test-034"))
    # A free modifier under a priced item: the sum still matches the subtotal...
    reply["line_items"].append(
        {"description": "EXTRA SAUCE", "quantity": "1", "unit_price": None, "amount": "0",
         "confidence": 0.97, "source_token_ids": []}
    )  # fmt: skip
    fields, lines = _checked(reply)
    f = {x.name: x for x in fields}
    assert not f["subtotal"].needs_review  # ...so the subtotal stays confirmed,
    assert all(not l.needs_review for l in lines[:-1])  # and so do the priced lines,
    extra = lines[-1]
    assert extra.needs_review and extra.confidence <= 0.8  # but the zero line goes to a human.
    assert UNCONFIRMED_LINE in extra.reasons


def test_per_field_threshold_sends_only_that_field_to_review():
    reply = oracle_reply(load_doc("cord-test-034"), confidence=0.9)
    reply["tax"]["source_token_ids"] = []  # tax capped at 0.6 either way
    strict_total = Thresholds(0.85, {"total": 0.99})
    f = {x.name: x for x in _checked(reply, strict_total)[0]}
    assert f["total"].confidence == pytest.approx(0.95)
    assert f["total"].needs_review  # 0.95 < 0.99
    assert not f["subtotal"].needs_review  # default 0.85 still applies elsewhere


def test_line_threshold_key():
    reply = oracle_reply(load_doc("cord-test-034"))
    _, lines = _checked(reply, Thresholds(0.85, {"line": 0.99}))
    assert all(l.needs_review for l in lines)


def test_thresholds_reject_unknown_fields_and_bad_values():
    with pytest.raises(ValueError, match="unknown field"):
        Thresholds(0.85, {"totl": 0.9})
    with pytest.raises(ValueError, match="between 0 and 1"):
        Thresholds(0.85, {"total": 1.5})


def test_threshold_env_parsing():
    assert _parse_thresholds("discount=0.95, line = 0.9,") == {"discount": 0.95, "line": 0.9}
    assert _parse_thresholds("") == {}
    with pytest.raises(ValueError, match="name=value"):
        _parse_thresholds("discount")
    assert Thresholds(0.85, {"discount": 0.95}).describe() == "0.85 (discount 0.95)"
