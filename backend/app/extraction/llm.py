"""LLM clients behind one small interface.

    client.extract(ocr_doc, image_bytes, media_type) -> LLMResult

Four implementations:
  * ClaudeCodeClient – Claude through the locally installed Claude Code CLI, using the
                      user's own Claude Code login (subscription). The default for
                      local runs: no API key needed. Text only (OCR tokens, no image).
  * AnthropicClient – Claude through the API (structured outputs, image + tokens).
  * FakeLLMClient   – offline and deterministic; tests and CI use it. By default it
                      answers with the regex baseline dressed up as an LLM reply, so
                      the whole pipeline runs end to end with no key. Its accuracy
                      numbers say nothing about Claude.
  * ReplayClient    – wraps a real client and caches each reply on disk keyed by the
                      exact request. Run the eval once with a key, commit the cache,
                      and CI can re-check the pipeline against real Claude outputs
                      for free.
"""

from __future__ import annotations

import atexit
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..config import PRICING_PER_MTOK, Settings
from ..ocr import OcrDocument
from .prompt import SYSTEM_PROMPT, user_prompt
from .schema import EXTRACTION_JSON_SCHEMA, Extraction


class ExtractionError(RuntimeError):
    pass


@dataclass
class LLMResult:
    data: dict  # raw JSON object, validated later against schema.Extraction
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    cached: bool = False
    # "api" = billed per token; "subscription" = counted against the user's Claude plan,
    # so there is no per-call dollar cost to report (tokens are still recorded).
    billing: str = "api"

    @property
    def cost_usd(self) -> float:
        if self.billing != "api":
            return 0.0
        inp, out = PRICING_PER_MTOK.get(self.model, (0.0, 0.0))
        return (self.input_tokens * inp + self.output_tokens * out) / 1_000_000


class LLMClient(Protocol):
    name: str
    model: str

    def extract(self, doc: OcrDocument | None, image: bytes | None, media_type: str) -> LLMResult: ...


class AnthropicClient:
    name = "anthropic"

    def __init__(self, model: str, send_image: bool = True, effort: str = "low"):
        import anthropic  # imported here so the fake path never needs the SDK configured

        self._sdk = anthropic
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        self.model = model
        self.send_image = send_image
        self.effort = effort

    def build_request(self, doc: OcrDocument | None, image: bytes | None, media_type: str) -> dict:
        content: list[dict] = []
        if image is not None and (self.send_image or doc is None):
            content.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": base64.b64encode(image).decode()},
                }
            )
        content.append({"type": "text", "text": user_prompt(doc)})
        return {
            "model": self.model,
            "max_tokens": 8000,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": content}],
            "output_config": {
                "effort": self.effort,  # extraction is reading, not reasoning; low keeps cost/latency down
                "format": {"type": "json_schema", "schema": EXTRACTION_JSON_SCHEMA},
            },
        }

    def extract(self, doc: OcrDocument | None, image: bytes | None, media_type: str) -> LLMResult:
        req = self.build_request(doc, image, media_type)
        t0 = time.perf_counter()
        try:
            resp = self.client.messages.create(**req)
        except self._sdk.APIStatusError as e:  # 4xx/5xx after the SDK's own retries
            raise ExtractionError(f"Claude API error {e.status_code}: {e.message}") from e
        except self._sdk.APIConnectionError as e:
            raise ExtractionError(f"Claude API unreachable: {e}") from e
        latency = (time.perf_counter() - t0) * 1000
        if resp.stop_reason != "end_turn":  # max_tokens, refusal, schema_enforcement_failed
            raise ExtractionError(f"no usable output (stop_reason={resp.stop_reason})")
        text = next((b.text for b in reversed(resp.content) if b.type == "text"), None)
        if text is None:
            raise ExtractionError("model returned no text block")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ExtractionError(f"invalid JSON from model: {e}") from e
        return LLMResult(
            data=data,
            model=resp.model,
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            latency_ms=latency,
        )


# --- Claude Code CLI -------------------------------------------------------------

_JSON_INSTRUCTIONS = """

Output format: reply with ONE JSON object and nothing else (no prose, no code fences).
It must validate against this JSON Schema:
"""

# Variables removed from the CLI's environment:
#   CLAUDECODE            - set inside a Claude Code session; makes the CLI refuse a nested launch.
#   ANTHROPIC_API_KEY,    - so the call can only use the user's Claude Code login and never
#   ANTHROPIC_AUTH_TOKEN    bills an API key by accident.
_STRIP_ENV = ("CLAUDECODE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def find_claude_cli(explicit: str = "") -> str | None:
    """Path to the Claude Code CLI, or None. On Windows prefer the native claude.exe over
    the npm .cmd shim: arguments pass through cmd.exe unchanged that way."""
    if explicit:
        return explicit if Path(explicit).exists() or shutil.which(explicit) else None
    found = shutil.which("claude")
    if not found:
        return None
    if sys.platform == "win32" and not found.lower().endswith(".exe"):
        exe = Path(found).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.exists():
            return str(exe)
    return found


def _strip_fences(text: str) -> str:
    text = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return m.group(1) if m else text


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


class ClaudeCodeClient:
    """Runs `claude -p` headless, one turn, no tools, prompt on stdin.

    Auth is whatever the CLI is logged in with (`claude auth login`), or
    CLAUDE_CODE_OAUTH_TOKEN if set (it passes through). Usage counts against the user's
    Claude subscription, so `cost_usd` is 0 and token counts are recorded instead.

    Structured output is asked for in the system prompt and checked with the same
    Pydantic model the API path uses; one retry on invalid JSON, then ExtractionError.
    """

    name = "claude_code"

    def __init__(
        self,
        model: str = "opus",
        cli: str | None = None,
        effort: str = "low",
        timeout_s: float = 240.0,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
    ):
        self.cli = cli or find_claude_cli()
        if not self.cli:
            raise ExtractionError("Claude Code CLI not found on PATH (set INVOICEFLOW_CLAUDE_BIN)")
        self.model = model
        self.effort = effort
        self.timeout_s = timeout_s
        self._run = runner or subprocess.run
        self.system_prompt = SYSTEM_PROMPT + _JSON_INSTRUCTIONS + json.dumps(EXTRACTION_JSON_SCHEMA)
        # A file, not an argument: multi-line arguments are fragile through Windows shims.
        fd, self._system_file = tempfile.mkstemp(prefix="invoiceflow-system-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(self.system_prompt)
        atexit.register(_remove_quietly, self._system_file)

    def command(self) -> list[str]:
        return [
            self.cli,
            "-p",
            "--output-format",
            "json",
            "--model",
            self.model,
            "--max-turns",
            "1",
            "--tools",
            "",  # no Bash/Read/Edit/...: pure text in, text out
            "--system-prompt-file",
            self._system_file,
            "--strict-mcp-config",  # no MCP servers
            "--setting-sources",
            "",  # ignore user/project settings (hooks, plugins' config)
            "--no-session-persistence",
            "--effort",
            self.effort,
        ]

    @staticmethod
    def env() -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}
        return env  # CLAUDE_CODE_OAUTH_TOKEN, if set, is kept

    def _call(self, prompt: str) -> dict:
        try:
            proc = self._run(
                self.command(),
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=self.timeout_s,
                env=self.env(),
            )
        except subprocess.TimeoutExpired as e:
            raise ExtractionError(f"Claude Code CLI timed out after {self.timeout_s:.0f}s") from e
        except OSError as e:
            raise ExtractionError(f"could not start Claude Code CLI: {e}") from e
        try:
            out = json.loads(proc.stdout)
        except (json.JSONDecodeError, TypeError) as e:
            tail = (proc.stderr or proc.stdout or "").strip()[-300:]
            raise ExtractionError(f"Claude Code CLI gave no JSON (exit {proc.returncode}): {tail}") from e
        if not isinstance(out, dict):
            raise ExtractionError(f"Claude Code CLI gave unexpected JSON: {str(out)[:300]}")
        if out.get("is_error"):
            raise ExtractionError(f"Claude Code CLI error: {str(out.get('result') or out.get('subtype'))[:300]}")
        return out

    def extract(self, doc: OcrDocument | None, image: bytes | None, media_type: str) -> LLMResult:
        if doc is None or not doc.tokens:
            # The CLI path sends text only; without OCR there is nothing to read.
            raise ExtractionError("claude_code provider needs OCR tokens (images are not sent)")
        prompt = user_prompt(doc) + "\n\nReturn the JSON object now."
        t0 = time.perf_counter()
        tin = tout = 0
        model = self.model
        last_err = ""
        for attempt in range(2):
            out = self._call(
                prompt
                if attempt == 0
                else prompt + f"\n\nYour previous reply was not valid ({last_err}). Reply with the JSON object only."
            )
            usage = out.get("usage") or {}
            tin += (
                int(usage.get("input_tokens") or 0)
                + int(usage.get("cache_creation_input_tokens") or 0)
                + int(usage.get("cache_read_input_tokens") or 0)
            )
            tout += int(usage.get("output_tokens") or 0)
            model = next(iter(out.get("modelUsage") or {}), None) or model
            try:
                data = json.loads(_strip_fences(str(out.get("result") or "")))
                Extraction.model_validate(data)
            except (json.JSONDecodeError, ValueError) as e:
                last_err = f"{type(e).__name__}: {str(e)[:200]}"
                continue
            return LLMResult(
                data=data,
                model=model,
                input_tokens=tin,
                output_tokens=tout,
                latency_ms=(time.perf_counter() - t0) * 1000,
                billing="subscription",
            )
        raise ExtractionError(f"invalid JSON from Claude Code after retry: {last_err}")


class FakeLLMClient:
    """Deterministic stand-in. Pass `responder` to script exact replies in tests."""

    name = "fake"
    model = "fake"

    def __init__(self, responder: Callable[[OcrDocument | None], dict] | None = None):
        self.responder = responder or _baseline_as_llm
        self.calls = 0

    def extract(self, doc: OcrDocument | None, image: bytes | None, media_type: str) -> LLMResult:
        self.calls += 1
        t0 = time.perf_counter()
        data = self.responder(doc)
        return LLMResult(data=data, model=self.model, latency_ms=(time.perf_counter() - t0) * 1000)


def _baseline_as_llm(doc: OcrDocument | None) -> dict:
    from .baseline import extract_baseline

    if doc is None:
        empty = {"value": None, "confidence": 0.3, "source_token_ids": []}
        return {
            **{k: dict(empty) for k in ["subtotal", "tax", "service_charge", "discount", "total"]},
            "line_items": [],
        }
    data = extract_baseline(doc).model_dump()
    # Pretend to be a fairly confident model so validation, not the client, decides routing.
    for k in ["subtotal", "tax", "service_charge", "discount", "total"]:
        data[k]["confidence"] = 0.9 if data[k]["value"] else 0.95
    for li in data["line_items"]:
        li["confidence"] = 0.9
    return data


class ReplayClient:
    """Cache-through wrapper. `inner=None` means replay-only (raises on a miss)."""

    name = "replay"

    def __init__(self, cache_dir: Path, inner: LLMClient | None, model: str):
        self.cache_dir = cache_dir
        self.inner = inner
        self.model = model
        cache_dir.mkdir(parents=True, exist_ok=True)

    def key(self, doc: OcrDocument | None, image: bytes | None) -> str:
        h = hashlib.sha256()
        h.update(self.model.encode())
        h.update(SYSTEM_PROMPT.encode())
        h.update(json.dumps(EXTRACTION_JSON_SCHEMA, sort_keys=True).encode())
        h.update(user_prompt(doc).encode())
        h.update(hashlib.sha256(image or b"").digest())
        return h.hexdigest()[:32]

    def extract(self, doc: OcrDocument | None, image: bytes | None, media_type: str) -> LLMResult:
        path = self.cache_dir / f"{self.key(doc, image)}.json"
        if path.exists():
            rec = json.loads(path.read_text("utf-8"))
            return LLMResult(**rec, cached=True)
        if self.inner is None:
            raise ExtractionError(f"replay cache miss: {path.name}")
        res = self.inner.extract(doc, image, media_type)
        path.write_text(
            json.dumps(
                {
                    "data": res.data,
                    "model": res.model,
                    "input_tokens": res.input_tokens,
                    "output_tokens": res.output_tokens,
                    "latency_ms": res.latency_ms,
                    "billing": res.billing,
                },
                indent=1,
            ),
            "utf-8",
        )
        return res


def resolve_provider(settings: Settings) -> str:
    """auto: Claude Code login if the CLI is installed (local default), else the API if a
    key is set, else the offline fake."""
    choice = settings.llm_client
    if choice == "auto":
        if find_claude_cli(settings.claude_bin):
            return "claude_code"
        return "anthropic" if settings.anthropic_api_key_set else "fake"
    return choice


def make_client(settings: Settings) -> LLMClient:
    choice = resolve_provider(settings)
    if choice == "claude_code":
        return ClaudeCodeClient(
            settings.claude_code_model,
            cli=find_claude_cli(settings.claude_bin),
            effort=settings.claude_code_effort,
            timeout_s=settings.claude_code_timeout,
        )
    if choice == "anthropic":
        return AnthropicClient(settings.model, send_image=settings.send_image)
    if choice == "fake":
        return FakeLLMClient()
    raise ValueError(f"unknown LLM_PROVIDER={settings.llm_client!r} (use auto|claude_code|anthropic|fake)")
