"""Bearer-token auth for approvals and admin routes. The approver's name comes from the token, never from the body.

TT_APPROVER_TOKENS  "Treasurer:<token>,CFO:<token>"  one distinct token per approver
TT_ADMIN_TOKEN      token for kill / reset / recompute
Unset means the routes refuse every request (503). TT_DEMO_INSECURE_NO_AUTH=1 turns auth off for a local demo.
"""
from __future__ import annotations

import hmac
import logging
import os

from fastapi import Header, HTTPException

DEMO_FLAG = "TT_DEMO_INSECURE_NO_AUTH"
log = logging.getLogger("auth")


def demo() -> bool:
    return os.getenv(DEMO_FLAG) == "1"


def _bearer(authorization: str | None) -> bytes:
    scheme, _, token = (authorization or "").partition(" ")
    return token.strip().encode() if scheme.lower() == "bearer" else b""


def _approver_tokens() -> dict[str, bytes]:
    pairs = (p.partition(":") for p in os.getenv("TT_APPROVER_TOKENS", "").split(","))
    tokens = {name.strip(): tok.strip().encode() for name, _, tok in pairs if name.strip() and tok.strip()}
    # a token shared by two names would let one credential approve twice: treat it as not configured
    return tokens if len(set(tokens.values())) == len(tokens) else {}


def _unauthorized(what: str) -> HTTPException:
    return HTTPException(401, f"a valid {what} bearer token is required", {"WWW-Authenticate": "Bearer"})


def approver(authorization: str | None = Header(default=None)) -> str | None:
    """Name of the approver who owns the presented token. None only in demo mode (the body's name is then used)."""
    if demo():
        return None
    tokens = _approver_tokens()
    if not tokens:
        raise HTTPException(503, "approvals are disabled: TT_APPROVER_TOKENS is not set (or reuses a token)")
    got = _bearer(authorization)
    names = [name for name, tok in tokens.items() if hmac.compare_digest(got, tok)]  # no early exit
    if not names:
        raise _unauthorized("approver")
    return names[0]


def admin(authorization: str | None = Header(default=None)) -> None:
    if demo():
        return
    want = os.getenv("TT_ADMIN_TOKEN", "").strip().encode()
    if not want:
        raise HTTPException(503, "admin routes are disabled: TT_ADMIN_TOKEN is not set")
    if not hmac.compare_digest(_bearer(authorization), want):
        raise _unauthorized("admin")


def warn_at_startup() -> None:
    if demo():
        log.warning("!!! %s=1: AUTHENTICATION IS OFF. Anyone who can reach this server can approve proposals under "
                    "any name and use kill/reset. Local demo only; never expose this port. !!!", DEMO_FLAG)
    elif not _approver_tokens() or not os.getenv("TT_ADMIN_TOKEN", "").strip():
        log.warning("TT_APPROVER_TOKENS and/or TT_ADMIN_TOKEN is not set: the routes they protect will answer 503")
