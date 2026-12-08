"""LLM Client for OpenAI-compatible endpoints (vLLM, Ollama, SGLang, OpenRouter, Cloud GPU instances)."""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any, AsyncGenerator, Dict, List, Optional
import httpx
from pydantic import BaseModel
from towiu.config import ModelProviderConfig


class ChatMessage(BaseModel):
    role: str
    content: Optional[str] = None
    name: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    tool_call_id: Optional[str] = None


RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}


class LLMClient:
    """Async client interacting with OpenAI-compatible API servers.

    Retries transient failures (429/5xx/timeouts) with exponential backoff and
    jitter, honoring a provider-supplied Retry-After header when present.
    """

    def __init__(
        self,
        config: ModelProviderConfig,
        max_retries: int = 4,
        base_backoff: float = 1.5,
        timeout: float = 180.0,
    ):
        self.config = config
        self.base_url = config.base_url.rstrip("/")
        self.max_retries = max_retries
        self.base_backoff = base_backoff
        self.timeout = timeout
        self.headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.api_key}",
        }

    def _payload(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        stream: bool,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.config.model_name,
            "messages": messages,
            "temperature": self.config.temperature,
            "top_p": self.config.top_p,
            "max_tokens": self.config.max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if stream:
            payload["stream"] = True
            # Ask providers to report token usage on the final streamed chunk.
            payload["stream_options"] = {"include_usage": True}
        return payload

    def _retry_delay(self, attempt: int, retry_after: Optional[str]) -> float:
        if retry_after is not None:
            try:
                delay = min(float(retry_after), 60.0)
            except ValueError:
                delay = self.base_backoff * (2 ** attempt)
        else:
            delay = self.base_backoff * (2 ** attempt)
        return delay + random.uniform(0, 0.5)  # jitter to avoid thundering herd

    async def _post_with_retries(self, payload: Dict[str, Any]) -> httpx.Response:
        url = f"{self.base_url}/chat/completions"
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(url, headers=self.headers, json=payload)
                if resp.status_code in RETRYABLE_STATUS:
                    last_error = RuntimeError(
                        f"Provider returned {resp.status_code}: {resp.text[:300]}"
                    )
                    retry_after = resp.headers.get("retry-after")
                else:
                    resp.raise_for_status()
                    return resp
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_error = e
                retry_after = None

            if attempt >= self.max_retries:
                break
            await asyncio.sleep(self._retry_delay(attempt, retry_after))

        raise RuntimeError(
            f"LLM request failed after {self.max_retries + 1} attempts: {last_error}"
        )

    async def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        stream: bool = False,
    ) -> Dict[str, Any]:
        payload = self._payload(messages, tools, stream=False)
        resp = await self._post_with_retries(payload)
        return resp.json()

    async def stream_chat_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Stream SSE completion chunks, retrying transient errors before first chunk."""
        url = f"{self.base_url}/chat/completions"
        payload = self._payload(messages, tools, stream=True)
        last_error: Exception | None = None

        for attempt in range(self.max_retries + 1):
            yielded_any = False
            retry_after: Optional[str] = None
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    async with client.stream("POST", url, headers=self.headers, json=payload) as resp:
                        if resp.status_code in RETRYABLE_STATUS:
                            body = await resp.aread()
                            last_error = RuntimeError(
                                f"Provider returned {resp.status_code}: {body.decode('utf-8', errors='replace')[:300]}"
                            )
                            retry_after = resp.headers.get("retry-after")
                        else:
                            resp.raise_for_status()
                            async for line in resp.aiter_lines():
                                if not line:
                                    continue
                                if line.startswith("data: "):
                                    raw_data = line[len("data: "):].strip()
                                    if raw_data == "[DONE]":
                                        return
                                    try:
                                        chunk = json.loads(raw_data)
                                    except Exception:
                                        continue
                                    yielded_any = True
                                    yield chunk
                            return
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if yielded_any:
                    raise RuntimeError(f"LLM stream interrupted after partial output: {e}") from e
                last_error = e
                retry_after = None

            if attempt >= self.max_retries:
                break
            await asyncio.sleep(self._retry_delay(attempt, retry_after))

        raise RuntimeError(
            f"LLM stream failed after {self.max_retries + 1} attempts: {last_error}"
        )
