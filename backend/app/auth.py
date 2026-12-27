"""Who is asking: OIDC bearer tokens, checked on every request that reads or changes data.

The web app signs in with Authorization Code + PKCE (web/lib/oidc.ts) and sends the
access token. Here we check it: the signature against the identity provider's published
keys (JWKS), the issuer, the audience (`invoiceflow-api`) and the expiry. The person and
their role come only from the token, never from the request body, so nobody can approve
as somebody else. Roles are Keycloak realm roles (clerk / ap_manager / admin); with Okta
or Entra ID they come from groups mapped to the same names.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, Request

from .config import ROLES, Settings, User

log = logging.getLogger(__name__)


@lru_cache
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=300)


def jwks_key(token: str, settings: Settings):
    url = settings.oidc_jwks_url or f"{settings.oidc_issuer.rstrip('/')}/protocol/openid-connect/certs"
    return _jwks_client(url).get_signing_key_from_jwt(token).key


def verify_token(token: str, settings: Settings, key_for: Callable = jwks_key) -> dict:
    try:
        return jwt.decode(
            token,
            key_for(token, settings),
            algorithms=["RS256"],
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iat", "iss", "sub", "aud"]},
            leeway=30,
        )
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(401, "your sign-in has expired: sign in again") from e
    except jwt.PyJWTError as e:
        log.info("token rejected: %s", e)
        raise HTTPException(401, "invalid access token") from e
    except Exception as e:  # the identity provider's keys could not be fetched
        log.warning("token verification failed: %s", type(e).__name__)
        raise HTTPException(401, "could not verify the access token") from e


def user_from_claims(claims: dict, settings: Settings) -> User:
    roles = [r for r in (claims.get("realm_access") or {}).get("roles", []) if r in ROLES]
    if not roles:
        raise HTTPException(403, "your account has no InvoiceFlow role (clerk, ap_manager or admin)")
    role = max(roles, key=ROLES.index)
    return User(
        id=claims.get("preferred_username") or claims["sub"],
        name=claims.get("name") or claims.get("preferred_username") or claims["sub"],
        role=role,
        approval_limit=settings.approval_limits.get(role),
    )


def current_user(request: Request) -> User:
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "sign in first: no access token was sent")
    svc = request.app.state.svc
    claims = verify_token(header[7:].strip(), svc.settings, request.app.state.key_for)
    return user_from_claims(claims, svc.settings)


def require(role: str) -> Callable[..., User]:
    """FastAPI dependency: the signed-in user, who must hold `role` or a stronger one."""

    def dep(user: User = Depends(current_user)) -> User:
        if not user.has(role):
            raise HTTPException(403, f"this needs the {role} role; you are signed in as {user.role}")
        return user

    return dep
