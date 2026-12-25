"""promptfoo custom provider: runs OUR extraction client on one CORD receipt.

promptfoo calls `call_api(prompt, options, context)`. The "prompt" is just the
doc id (see promptfooconfig.yaml); the real prompt is built by app/extraction/prompt.py
so promptfoo tests exactly what production runs.

Client choice comes from the provider config `llm:` (fake | anthropic | replay).
`replay` reads the replies that `run_eval.py --llm claude_code` cached, under the same key.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_settings  # noqa: E402
from app.extraction.llm import AnthropicClient, FakeLLMClient, ReplayClient  # noqa: E402
from app.ocr import tokens_from_cord  # noqa: E402


def _client(kind: str):
    settings = get_settings()
    cache = ROOT / "evals" / "cache"
    if kind == "anthropic":
        return ReplayClient(cache, AnthropicClient(settings.model), settings.model)
    if kind == "replay":
        return ReplayClient(cache, None, f"claude_code:{settings.claude_code_model}")
    return FakeLLMClient()


def call_api(prompt: str, options: dict, context: dict) -> dict:
    cfg = (options or {}).get("config", {})
    docs_dir = Path(cfg.get("docs_dir") or get_settings().cord_dir / "docs")
    if not docs_dir.is_absolute():
        docs_dir = ROOT / docs_dir
    doc_id = context["vars"]["doc_id"]
    doc = json.loads((docs_dir / f"{doc_id}.json").read_text("utf-8"))
    img = docs_dir.parent / doc["image"]
    res = _client(cfg.get("llm", "fake")).extract(
        tokens_from_cord(doc), img.read_bytes() if img.exists() else None, "image/png"
    )
    return {
        "output": json.dumps(res.data),
        "tokenUsage": {
            "prompt": res.input_tokens,
            "completion": res.output_tokens,
            "total": res.input_tokens + res.output_tokens,
        },
        "cost": res.cost_usd,
        "latencyMs": res.latency_ms,
    }
