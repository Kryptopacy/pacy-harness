"""Dynamic Model Discovery Service: Prevents model obsolescence by querying live provider endpoints."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List
import httpx
from pydantic import BaseModel


class DiscoveredModel(BaseModel):
    id: str
    created: int | None = None
    owned_by: str | None = None


class DynamicModelRegistry:
    """Queries provider /models endpoints in real-time to fetch active model versions."""

    @staticmethod
    async def fetch_live_models(base_url: str, api_key: str) -> List[DiscoveredModel]:
        """Queries standard /v1/models endpoint of any provider to discover current released checkpoints."""
        clean_url = base_url.rstrip("/")
        if clean_url.endswith("/v1"):
            models_endpoint = f"{clean_url}/models"
        elif clean_url.endswith("/v4"):
            models_endpoint = f"{clean_url}/models"
        else:
            models_endpoint = f"{clean_url}/v1/models"

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(models_endpoint, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    raw_list = data.get("data", [])
                    return [
                        DiscoveredModel(
                            id=m.get("id"),
                            created=m.get("created"),
                            owned_by=m.get("owned_by"),
                        )
                        for m in raw_list if isinstance(m, dict) and "id" in m
                    ]
        except Exception:
            pass

        return []
