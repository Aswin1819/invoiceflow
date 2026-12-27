"""All runtime settings in one place, read from environment variables.

A `.env` file in the repository root, if present, fills in variables that are not
already set (see .env.example). Apart from passing the environment through to the
Claude Code CLI, nothing else reads os.environ, so this file is the full list of knobs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # invoiceflow/


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Minimal .env reader: KEY=VALUE lines, `#` comments; real env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text("utf-8").splitlines():
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


load_dotenv()


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


# USD per million tokens. Source: Anthropic pricing table (checked 2026-12).
# Kept here, not fetched, so cost numbers in evals are reproducible.
PRICING_PER_MTOK = {
    "claude-sonnet-5-6": (2.00, 10.00),
    "claude-opus-5-6": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "fake": (0.0, 0.0),
}


def _parse_thresholds(raw: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for part in raw.split(","):
        if not part.strip():
            continue
        name, sep, value = part.partition("=")
        if not sep:
            raise ValueError(f"INVOICEFLOW_FIELD_THRESHOLDS: expected name=value, got {part.strip()!r}")
        out[name.strip()] = float(value)
    return out


def _parse_pairs(raw: str, what: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in raw.split(","):
        if not part.strip():
            continue
        name, sep, value = part.partition("=")
        if not sep or not name.strip() or not value.strip():
            raise ValueError(f"{what}: expected name=value, got {part.strip()!r}")
        out[name.strip()] = value.strip()
    return out


# Realm roles, weakest first. Each role can do everything the roles before it can.
ROLES = ("clerk", "ap_manager", "admin")


@dataclass(frozen=True)
class User:
    """The person acting, as proven by their access token (see app/auth.py)."""

    id: str  # the identity provider's username; recorded on corrections and approvals
    name: str
    role: str  # the strongest of ROLES the token carries
    approval_limit: float | None  # in the base currency; None = no limit

    def has(self, role: str) -> bool:
        return ROLES.index(self.role) >= ROLES.index(role)

    @property
    def is_manager(self) -> bool:
        return self.has("ap_manager")


@dataclass(frozen=True)
class Settings:
    # SQLite by default so the app runs with zero infrastructure; docker compose
    # sets this to the Postgres URL.
    database_url: str = field(
        default_factory=lambda: _env("DATABASE_URL", f"sqlite:///{(ROOT / 'data' / 'invoiceflow.db').as_posix()}")
    )
    # LLM backend: claude_code | anthropic | fake | auto. "auto" = the local Claude Code
    # login if the CLI is installed, else the API if ANTHROPIC_API_KEY is set, else fake.
    # INVOICEFLOW_LLM is the older name and still works.
    llm_client: str = field(default_factory=lambda: _env("LLM_PROVIDER", _env("INVOICEFLOW_LLM", "auto")))
    # Claude Code provider: model alias or full id, CLI path, effort, per-call timeout.
    claude_code_model: str = field(default_factory=lambda: _env("INVOICEFLOW_CLAUDE_CODE_MODEL", "opus"))
    claude_bin: str = field(default_factory=lambda: _env("INVOICEFLOW_CLAUDE_BIN", ""))
    claude_code_effort: str = field(default_factory=lambda: _env("INVOICEFLOW_CLAUDE_CODE_EFFORT", "low"))
    claude_code_timeout: float = field(default_factory=lambda: float(_env("INVOICEFLOW_CLAUDE_CODE_TIMEOUT", "240")))
    model: str = field(default_factory=lambda: _env("INVOICEFLOW_MODEL", "claude-sonnet-5-6"))
    send_image: bool = field(default_factory=lambda: _env("INVOICEFLOW_SEND_IMAGE", "1") == "1")
    # Fields whose calibrated confidence is below this go to a human.
    review_threshold: float = field(default_factory=lambda: float(_env("INVOICEFLOW_REVIEW_THRESHOLD", "0.85")))
    # Per-field overrides, "name=value" pairs; names are header fields or "line".
    # Discount is stricter by default: its sign and placement are where readers slip.
    # The invoice date is looser: a wrong date moves a due date, not the amount paid (D20).
    field_thresholds: dict[str, float] = field(
        default_factory=lambda: _parse_thresholds(
            _env("INVOICEFLOW_FIELD_THRESHOLDS", "discount=0.95,invoice_date=0.75")
        )
    )
    # 3-way match tolerance on unit price (fraction) – 1% is a common AP policy.
    price_tolerance: float = field(default_factory=lambda: float(_env("INVOICEFLOW_PRICE_TOLERANCE", "0.01")))
    # Local OCR for documents outside the CORD set: auto (RapidOCR if installed) | rapidocr | none.
    ocr_engine: str = field(default_factory=lambda: _env("INVOICEFLOW_OCR", "auto"))
    # Money rules. The company books in one currency; foreign invoices are converted
    # with a static table for approval limits only (never for posting).
    base_currency: str = field(default_factory=lambda: _env("INVOICEFLOW_BASE_CURRENCY", "IDR"))
    fx_to_base: dict[str, float] = field(
        default_factory=lambda: {
            k.upper(): float(v)
            for k, v in _parse_pairs(_env("INVOICEFLOW_FX", "SGD=12000,USD=16000,EUR=17500"), "INVOICEFLOW_FX").items()
        }
    )
    # A matched, clean invoice above this (base currency) still waits for a manager.
    auto_approve_limit: float = field(default_factory=lambda: float(_env("INVOICEFLOW_AUTO_APPROVE_LIMIT", "25000000")))
    # Sign-in (DECISIONS.md D27). Tokens come from an OIDC provider: Keycloak in
    # docker compose, the dev IdP without Docker, the customer's Okta or Entra ID in
    # production. The issuer is the browser-facing URL the tokens name; the JWKS URL
    # may differ when the API reaches the provider over another network.
    oidc_issuer: str = field(
        default_factory=lambda: _env("INVOICEFLOW_OIDC_ISSUER", "http://localhost:8301/realms/invoiceflow")
    )
    oidc_jwks_url: str = field(default_factory=lambda: _env("INVOICEFLOW_OIDC_JWKS_URL", ""))
    oidc_audience: str = field(default_factory=lambda: _env("INVOICEFLOW_OIDC_AUDIENCE", "invoiceflow-api"))
    # Each role's approval limit (base currency). A role not listed may approve any amount.
    approval_limits: dict[str, float] = field(
        default_factory=lambda: {
            k: float(v)
            for k, v in _parse_pairs(
                _env("INVOICEFLOW_APPROVAL_LIMITS", "clerk=25000000"), "INVOICEFLOW_APPROVAL_LIMITS"
            ).items()
        }
    )
    data_dir: Path = field(default_factory=lambda: Path(_env("INVOICEFLOW_DATA_DIR", str(ROOT / "data"))))
    upload_dir: Path = field(
        default_factory=lambda: Path(_env("INVOICEFLOW_UPLOAD_DIR", str(ROOT / "data" / "uploads")))
    )
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip()
            for o in _env("INVOICEFLOW_CORS", "http://localhost:3101,http://127.0.0.1:3101").split(",")
            if o.strip()
        )
    )

    @property
    def thresholds(self):  # -> app.extraction.validate.Thresholds (imported here to keep config a leaf)
        from .extraction.validate import Thresholds

        return Thresholds(self.review_threshold, self.field_thresholds)

    def to_base(self, amount: float, currency: str | None) -> float | None:
        """Amount in the base currency, or None when there is no rate (treated as
        'above every limit' by the callers, so an unknown currency needs a manager)."""
        cur = (currency or self.base_currency).upper()
        if cur == self.base_currency.upper():
            return amount
        rate = self.fx_to_base.get(cur)
        return amount * rate if rate else None

    @property
    def anthropic_api_key_set(self) -> bool:
        return bool(os.environ.get("ANTHROPIC_API_KEY"))

    @property
    def cord_dir(self) -> Path:
        return self.data_dir / "raw" / "cord"

    @property
    def derived_dir(self) -> Path:
        return self.data_dir / "derived"


def get_settings() -> Settings:
    return Settings()
