"""Outbound notification dispatcher (Discord, Slack, Webhooks) for TOWIU events."""

from __future__ import annotations

import httpx
from typing import Any, Dict, Optional
from towiu.config import HarnessConfig


async def dispatch_webhook(config: HarnessConfig, event: Dict[str, Any]) -> bool:
    """Dispatches event to configured webhook URL (Discord, Slack, or generic HTTP)."""
    url = config.webhook_url.strip()
    if not url:
        return False

    etype = event.get("type", "")
    if etype not in config.webhook_events:
        return False

    session_id = event.get("session_id", "default")

    # Format payload
    payload: Dict[str, Any]
    if "discord.com" in url:
        color = 0x10b981 if etype == "complete" else 0xf59e0b if etype == "approval_request" else 0xef4444
        desc = (
            f"**Session**: `{session_id}`\n"
            f"**Tool**: `{event.get('tool')}`\n"
            f"**Impact**: `{event.get('impact', {}).get('level')}`"
            if etype == "approval_request"
            else f"**Event**: `{etype}`\n**Message**: {event.get('message', 'Finished')}"
        )
        payload = {
            "embeds": [{
                "title": f"TOWIU Alert: {etype.replace('_', ' ').title()}",
                "description": desc,
                "color": color,
            }]
        }
    elif "slack.com" in url:
        payload = {
            "text": f"*[TOWIU Alert: {etype}]* Session: `{session_id}` - {event.get('message', event.get('tool', ''))}"
        }
    else:
        payload = {
            "source": "towiu_harness",
            "event": event,
        }

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.post(url, json=payload)
            return resp.status_code < 300
    except Exception:
        return False
