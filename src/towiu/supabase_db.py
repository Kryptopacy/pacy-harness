"""Optional Pacy Labs Supabase PostgREST persistence layer for TOWIU.

Uses the authenticated operator's own Supabase JWT (`Authorization: Bearer <jwt>`
+ `apikey: <anon_key>`), so Postgres Row-Level Security (RLS) enforces strict
per-user isolation with zero `service_role` secret required on the daemon.

All operations gracefully no-op when Supabase is not configured or when running
in local-dev / shared-token mode.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

from towiu.config import HarnessConfig


class SupabaseStore:
    """Thin async PostgREST client for TOWIU cloud persistence."""

    def __init__(self, supabase_url: str, anon_key: str, timeout: float = 8.0):
        self.rest_url = supabase_url.rstrip("/") + "/rest/v1"
        self.anon_key = anon_key
        self.timeout = timeout

    @classmethod
    def from_config(cls, config: HarnessConfig) -> Optional["SupabaseStore"]:
        if config.supabase_url and config.supabase_anon_key:
            return cls(config.supabase_url, config.supabase_anon_key)
        return None

    def _headers(self, user_jwt: str, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {
            "apikey": self.anon_key,
            "Authorization": f"Bearer {user_jwt}",
            "Content-Type": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    async def upsert_session(
        self,
        user_jwt: str,
        user_id: str,
        session_id: str,
        title: str,
        branch: Optional[str] = None,
        workspace_root: Optional[str] = None,
        policy: str = "safe_coding",
    ) -> bool:
        payload = {
            "id": session_id,
            "user_id": user_id,
            "title": title,
            "branch": branch,
            "workspace_root": workspace_root,
            "policy": policy,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    f"{self.rest_url}/towiu_sessions",
                    headers=self._headers(user_jwt, {"Prefer": "resolution=merge-duplicates"}),
                    json=payload,
                )
                return resp.status_code in (200, 201, 204)
        except Exception:
            return False

    async def record_eval_run(
        self,
        user_jwt: str,
        user_id: str,
        suite: str,
        total: int,
        passed: int,
        pass_rate: float,
        elapsed_seconds: float,
        results: List[Dict[str, Any]],
    ) -> bool:
        payload = {
            "user_id": user_id,
            "suite": suite,
            "total": total,
            "passed": passed,
            "pass_rate": pass_rate,
            "elapsed_seconds": elapsed_seconds,
            "results": results,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    f"{self.rest_url}/towiu_eval_runs",
                    headers=self._headers(user_jwt, {"Prefer": "return=minimal"}),
                    json=payload,
                )
                return resp.status_code in (200, 201, 204)
        except Exception:
            return False

    async def list_eval_runs(self, user_jwt: str, limit: int = 15) -> List[Dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(
                    f"{self.rest_url}/towiu_eval_runs",
                    headers=self._headers(user_jwt),
                    params={
                        "select": "id,suite,total,passed,pass_rate,elapsed_seconds,created_at",
                        "order": "created_at.desc",
                        "limit": str(max(1, min(limit, 50))),
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return data if isinstance(data, list) else []
        except Exception:
            pass
        return []

    async def get_user_settings(self, user_jwt: str, user_id: str) -> Optional[Dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(
                    f"{self.rest_url}/towiu_user_settings",
                    headers=self._headers(user_jwt),
                    params={
                        "user_id": f"eq.{user_id}",
                        "select": "default_policy,preferred_model_name,preferred_base_url,updated_at",
                        "limit": "1",
                    },
                )
                if resp.status_code == 200:
                    rows = resp.json()
                    if isinstance(rows, list) and rows:
                        return rows[0]
        except Exception:
            pass
        return None

    async def upsert_user_settings(
        self,
        user_jwt: str,
        user_id: str,
        default_policy: str,
        preferred_model_name: Optional[str] = None,
        preferred_base_url: Optional[str] = None,
    ) -> bool:
        payload = {
            "user_id": user_id,
            "default_policy": default_policy,
            "preferred_model_name": preferred_model_name,
            "preferred_base_url": preferred_base_url,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    f"{self.rest_url}/towiu_user_settings",
                    headers=self._headers(user_jwt, {"Prefer": "resolution=merge-duplicates"}),
                    json=payload,
                )
                return resp.status_code in (200, 201, 204)
        except Exception:
            return False
