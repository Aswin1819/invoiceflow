"""Locally signed access tokens, so the tests exercise the real token checks
(signature, issuer, audience, expiry, roles) without an identity provider running.

A throwaway RSA key is made once per test run; `key_for` stands in for the JWKS
lookup, and `token()` mints what Keycloak would issue for the demo users in
deploy/keycloak/realm-invoiceflow.json."""

from __future__ import annotations

import time
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import Settings

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)  # an attacker's key
_DEFAULTS = Settings()
ISSUER, AUDIENCE = _DEFAULTS.oidc_issuer, _DEFAULTS.oidc_audience

ROLES = {"clara": ["clerk"], "mona": ["ap_manager"], "milan": ["ap_manager"], "adam": ["admin"]}


def key_for(token: str, settings: Settings):
    return KEY.public_key()


def token(username: str = "clara", roles: list[str] | None = None, key=KEY, **claims) -> str:
    now = int(time.time())
    body = {
        "iss": ISSUER,
        "aud": [AUDIENCE, "account"],
        "sub": str(uuid.uuid5(uuid.NAMESPACE_URL, username)),
        "iat": now,
        "exp": now + 900,
        "preferred_username": username,
        "name": username.title(),
        "realm_access": {"roles": ROLES.get(username, []) if roles is None else roles},
        **claims,
    }
    return jwt.encode(body, key, "RS256", headers={"kid": "test"})


def as_user(username: str, **kw) -> dict[str, str]:
    """Request headers for a signed-in demo user."""
    return {"Authorization": f"Bearer {token(username, **kw)}"}
