"""The Claude Code CLI provider, tested offline: a fake runner stands in for subprocess.run,
so these tests never start the CLI or use the user's subscription."""

from __future__ import annotations

import json
import subprocess

import pytest

from app.config import Settings
from app.extraction import llm as llm_mod
from app.extraction.llm import ClaudeCodeClient, ExtractionError, LLMResult, resolve_provider
from app.ocr import tokens_from_cord

from .conftest import load_doc, oracle_reply


class FakeRunner:
    """Records each call and returns the queued CLI stdout payloads in order."""

    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.calls: list[dict] = []

    def __call__(self, cmd, **kw):
        self.calls.append({"cmd": cmd, **kw})
        out = self.payloads.pop(0)
        stdout = out if isinstance(out, str) else json.dumps(out)
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")


def cli_reply(result: str, is_error: bool = False, tin: int = 1200, tout: int = 300) -> dict:
    return {
        "type": "result",
        "is_error": is_error,
        "result": result,
        "usage": {
            "input_tokens": tin,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 50,
            "output_tokens": tout,
        },
        "modelUsage": {"claude-opus-5-6": {}},
    }


@pytest.fixture
def doc():
    return load_doc("cord-test-034")


def make(runner, **kw) -> ClaudeCodeClient:
    return ClaudeCodeClient(kw.pop("model", "opus"), cli="claude-test", runner=runner, **kw)


def test_success_parses_fenced_json_and_records_subscription_usage(doc, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-should-not-pass")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "oauth-test")
    reply = oracle_reply(doc)
    runner = FakeRunner(cli_reply("```json\n" + json.dumps(reply) + "\n```"))
    res = make(runner).extract(tokens_from_cord(doc), b"img", "image/png")

    assert isinstance(res, LLMResult)
    assert res.data == reply
    assert res.billing == "subscription" and res.cost_usd == 0.0
    assert res.model == "claude-opus-5-6"
    assert (res.input_tokens, res.output_tokens) == (1250, 300)

    call = runner.calls[0]
    cmd = call["cmd"]
    assert cmd[:2] == ["claude-test", "-p"]
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--model") + 1] == "opus"
    assert cmd[cmd.index("--max-turns") + 1] == "1"
    assert cmd[cmd.index("--tools") + 1] == ""  # no tools at all
    assert "[0]" in call["input"]  # prompt (OCR tokens) goes on stdin
    env = call["env"]
    assert "CLAUDECODE" not in env and "ANTHROPIC_API_KEY" not in env
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-test"


def test_invalid_json_is_retried_once(doc):
    reply = oracle_reply(doc)
    runner = FakeRunner(cli_reply("Here is the data: {oops"), cli_reply(json.dumps(reply)))
    res = make(runner).extract(tokens_from_cord(doc), None, "image/png")
    assert res.data == reply
    assert len(runner.calls) == 2
    assert "not valid" in runner.calls[1]["input"]
    assert res.input_tokens == 2 * 1250  # both attempts are counted


def test_schema_violation_counts_as_invalid(doc):
    bad = {"total": {"value": "1"}}  # missing fields
    runner = FakeRunner(cli_reply(json.dumps(bad)), cli_reply(json.dumps(bad)))
    with pytest.raises(ExtractionError, match="after retry"):
        make(runner).extract(tokens_from_cord(doc), None, "image/png")
    assert len(runner.calls) == 2


def test_is_error_is_a_clear_failure(doc):
    runner = FakeRunner(cli_reply("Failed to authenticate: this login reached its time limit", is_error=True))
    with pytest.raises(ExtractionError, match="Claude Code CLI error: Failed to authenticate"):
        make(runner).extract(tokens_from_cord(doc), None, "image/png")


def test_non_json_stdout_fails(doc):
    runner = FakeRunner("command not found")
    with pytest.raises(ExtractionError, match="no JSON"):
        make(runner).extract(tokens_from_cord(doc), None, "image/png")


def test_timeout_fails(doc):
    def runner(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    with pytest.raises(ExtractionError, match="timed out"):
        make(runner, timeout_s=5).extract(tokens_from_cord(doc), None, "image/png")


def test_no_ocr_is_refused_without_calling_the_cli():
    runner = FakeRunner()
    with pytest.raises(ExtractionError, match="needs OCR"):
        make(runner).extract(None, b"img", "image/png")
    assert runner.calls == []


def test_system_prompt_carries_the_schema():
    c = make(FakeRunner())
    assert '"line_items"' in c.system_prompt and "ONE JSON object" in c.system_prompt


def test_provider_selection(monkeypatch):
    monkeypatch.delenv("INVOICEFLOW_LLM", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(llm_mod, "find_claude_cli", lambda explicit="": "claude-test")
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    assert resolve_provider(Settings()) == "claude_code"  # local default when the CLI exists
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    assert resolve_provider(Settings()) == "fake"
    monkeypatch.setattr(llm_mod, "find_claude_cli", lambda explicit="": None)
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    assert resolve_provider(Settings()) == "fake"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert resolve_provider(Settings()) == "anthropic"
