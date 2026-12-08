"""Tests for Supabase/token auth resolution in the daemon."""

from __future__ import annotations

import asyncio
import pytest
from pathlib import Path

import towiu.server as server_module
from towiu.auth import authorize, AuthResult
from towiu.config import HarnessConfig


def make_config(**updates) -> HarnessConfig:
    base = HarnessConfig(workspace_root=str(Path.cwd()), secret_token="")
    return base.model_copy(deep=True, update=updates)


class TestSharedTokenMode:
    def test_correct_token_authenticates(self):
        config = make_config(secret_token="sekrit")
        result = asyncio.run(authorize(config, "sekrit"))
        assert result.authenticated and result.mode == "token"

    def test_wrong_token_rejected(self):
        config = make_config(secret_token="sekrit")
        result = asyncio.run(authorize(config, "wrong"))
        assert not result.authenticated

    def test_missing_token_rejected(self):
        config = make_config(secret_token="sekrit")
        result = asyncio.run(authorize(config, None))
        assert not result.authenticated


class TestOpenDevMode:
    def test_no_auth_configured_allows_all(self):
        config = make_config()
        result = asyncio.run(authorize(config, None))
        assert result.authenticated and result.mode == "none"


class TestSupabaseMode:
    def test_missing_token_rejected_when_supabase_configured(self):
        config = make_config(supabase_url="https://proj.supabase.co", supabase_anon_key="anon")
        result = asyncio.run(authorize(config, None))
        assert not result.authenticated
        assert "missing Supabase" in result.reason

    def test_unreachable_project_fails_closed(self):
        """A dead Supabase endpoint must reject, never fail open."""
        config = make_config(supabase_url="http://127.0.0.1:1", supabase_anon_key="anon")
        result = asyncio.run(authorize(config, "some-jwt"))
        assert not result.authenticated
        assert "unreachable" in result.reason

    def test_allowlist_blocks_other_emails(self, monkeypatch):
        config = make_config(
            supabase_url="https://proj.supabase.co", supabase_anon_key="anon",
            auth_allow_emails=["boss@pacylabs.xyz"],
        )
        from towiu import auth as auth_mod

        class FakeVerifier:
            async def verify(self, token):
                return AuthResult(authenticated=True, mode="supabase",
                                  user_id="u1", email="stranger@example.com")

        monkeypatch.setattr(auth_mod, "get_verifier", lambda cfg: FakeVerifier())
        result = asyncio.run(authorize(config, "jwt"))
        assert not result.authenticated
        assert "allowlist" in result.reason

    def test_allowlist_permits_listed_email(self, monkeypatch):
        config = make_config(
            supabase_url="https://proj.supabase.co", supabase_anon_key="anon",
            auth_allow_emails=["boss@pacylabs.xyz"],
        )
        from towiu import auth as auth_mod

        class FakeVerifier:
            async def verify(self, token):
                return AuthResult(authenticated=True, mode="supabase",
                                  user_id="u1", email="Boss@PacyLabs.xyz")

        monkeypatch.setattr(auth_mod, "get_verifier", lambda cfg: FakeVerifier())
        result = asyncio.run(authorize(config, "jwt"))
        assert result.authenticated


class TestAuthModeEndpoint:
    def test_mode_endpoint(self, monkeypatch):
        cfg = server_module.config.model_copy(deep=True, update={
            "secret_token": "", "supabase_url": "", "supabase_anon_key": "",
        })
        monkeypatch.setattr(server_module, "config", cfg)
        from fastapi.testclient import TestClient
        client = TestClient(server_module.app)
        resp = client.get("/auth/mode")
        assert resp.status_code == 200
        assert resp.json() == {"mode": "none", "allowlist_enabled": False}
