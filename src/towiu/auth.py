"""Authentication for the TOWIU daemon.

Two modes, resolved per request:

1. Supabase Auth (preferred): the client signs in via the dashboard
   (magic link, email+password, or Google OAuth) and presents the Supabase
   access token (JWT). The daemon verifies it against the Supabase Auth API
   (GET /auth/v1/user) — no extra dependencies, and revocation works:
   deleting a user in Supabase invalidates their tokens immediately.
   Optional allowlist restricts access to specific emails.

2. Shared secret token (local-dev fallback): PACY_SECRET_TOKEN, exactly as
   before. Dev deployments with neither configured run open on localhost.

Per-user identity is surfaced to the rest of the daemon so per-user
workspaces can hang off it later.
"""

from __future__ import annotations

import hmac
import time
from dataclasses import dataclass
from typing import Optional

import httpx

from towiu.config import HarnessConfig

MAX_AUTH_CACHE_ENTRIES = 1024


@dataclass
class AuthResult:
    authenticated: bool
    mode: str = "none"          # "supabase" | "token" | "none"
    user_id: Optional[str] = None
    email: Optional[str] = None
    reason: str = ""
    token: Optional[str] = None


class SupabaseVerifier:
    """Verifies Supabase access tokens against the project's Auth API, with a
    short TTL cache so a burst of requests doesn't hammer the endpoint."""

    def __init__(self, supabase_url: str, anon_key: str, cache_ttl_seconds: int = 60):
        self.base_url = supabase_url.rstrip("/")
        self.anon_key = anon_key
        self.cache_ttl = cache_ttl_seconds
        self._cache: dict[str, tuple[float, AuthResult]] = {}

    async def verify(self, token: str) -> AuthResult:
        cached = self._cache.get(token)
        if cached and cached[0] > time.monotonic():
            return cached[1]

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{self.base_url}/auth/v1/user",
                    headers={
                        "apikey": self.anon_key,
                        "Authorization": f"Bearer {token}",
                    },
                )
        except httpx.HTTPError as e:
            return AuthResult(authenticated=False, mode="supabase", reason=f"auth endpoint unreachable: {e}")

        if resp.status_code != 200:
            result = AuthResult(
                authenticated=False,
                mode="supabase",
                reason=f"invalid or expired token (HTTP {resp.status_code})",
            )
        else:
            user = resp.json()
            result = AuthResult(
                authenticated=True,
                mode="supabase",
                user_id=user.get("id"),
                email=user.get("email") or (user.get("user_metadata") or {}).get("email"),
            )

        now = time.monotonic()
        if len(self._cache) >= MAX_AUTH_CACHE_ENTRIES:
            expired = [k for k, (exp, _) in self._cache.items() if exp <= now]
            for k in expired:
                self._cache.pop(k, None)
            if len(self._cache) >= MAX_AUTH_CACHE_ENTRIES:
                self._cache.clear()
        self._cache[token] = (now + self.cache_ttl, result)
        return result


_verifier: Optional[SupabaseVerifier] = None


def get_verifier(config: HarnessConfig) -> Optional[SupabaseVerifier]:
    global _verifier
    if config.supabase_url and config.supabase_anon_key:
        if _verifier is None or _verifier.base_url != config.supabase_url:
            _verifier = SupabaseVerifier(config.supabase_url, config.supabase_anon_key)
        return _verifier
    return None


async def authorize(config: HarnessConfig, presented_token: Optional[str]) -> AuthResult:
    """Authorize a presented credential against the configured auth mode."""
    verifier = get_verifier(config)

    if verifier is not None:
        if not presented_token:
            return AuthResult(authenticated=False, mode="supabase", reason="missing Supabase access token")
        result = await verifier.verify(presented_token)
        if not result.authenticated:
            return result
        result.token = presented_token
        if config.auth_allow_emails:
            if (result.email or "").lower() not in {e.lower() for e in config.auth_allow_emails}:
                return AuthResult(
                    authenticated=False, mode="supabase",
                    user_id=result.user_id, email=result.email,
                    reason=f"email '{result.email}' is not on the daemon allowlist",
                )
        return result

    if config.secret_token:
        if presented_token and hmac.compare_digest(presented_token, config.secret_token):
            return AuthResult(authenticated=True, mode="token", email="shared-token-operator")
        return AuthResult(authenticated=False, mode="token", reason="invalid shared token")

    # No auth configured — local development only.
    return AuthResult(authenticated=True, mode="none", email="local-dev")
