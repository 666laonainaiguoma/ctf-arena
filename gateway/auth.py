"""Bearer-token hashing and team authentication."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from .config import GatewayConfig, TeamConfig


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token(prefix: str = "ctfg_") -> str:
    return prefix + secrets.token_urlsafe(32)


def parse_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def authenticate(config: GatewayConfig, authorization: str | None) -> TeamConfig | None:
    """Return the matching team, comparing token digests in constant time."""

    token = parse_bearer(authorization)
    if token is None:
        return None
    digest = hash_token(token)
    matched: TeamConfig | None = None
    for team in config.teams.values():
        # Do not short-circuit: compare every configured digest.
        if hmac.compare_digest(team.token_sha256, digest):
            matched = team
    return matched

