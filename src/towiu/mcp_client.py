"""Model Context Protocol (MCP) Client Manager for TOWIU.

Discovers `.mcp.json` or `towiu.mcp.json` in the workspace root, connects to
configured stdio or HTTP JSON-RPC 2.0 MCP servers, lists their tools, and
registers them dynamically into TOWIU's `ToolRegistry` under `mcp__<server>__<tool>`.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from pydantic import BaseModel, Field


class MCPServerConfig(BaseModel):
    name: str
    transport: str = "stdio"  # "stdio" | "http"
    command: Optional[str] = None
    args: List[str] = Field(default_factory=list)
    env: Dict[str, str] = Field(default_factory=dict)
    url: Optional[str] = None
    headers: Dict[str, str] = Field(default_factory=dict)


class MCPToolSpec(BaseModel):
    server_name: str
    remote_name: str
    qualified_name: str
    description: str = ""
    input_schema: Dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})


def load_mcp_configs(workspace_root: Path) -> List[MCPServerConfig]:
    """Read `.mcp.json` or `towiu.mcp.json` if present in workspace_root."""
    root = Path(workspace_root).resolve()
    cfg_path = root / ".mcp.json"
    if not cfg_path.exists():
        cfg_path = root / "towiu.mcp.json"
    if not cfg_path.exists():
        return []

    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return []

    servers_raw = raw.get("mcpServers") or raw.get("servers") or {}
    if not isinstance(servers_raw, dict):
        return []

    configs: List[MCPServerConfig] = []
    for name, spec in servers_raw.items():
        if not isinstance(spec, dict) or spec.get("disabled"):
            continue
        if spec.get("url"):
            configs.append(
                MCPServerConfig(
                    name=str(name),
                    transport="http",
                    url=str(spec["url"]),
                    headers={str(k): str(v) for k, v in (spec.get("headers") or {}).items()},
                )
            )
        elif spec.get("command"):
            configs.append(
                MCPServerConfig(
                    name=str(name),
                    transport="stdio",
                    command=str(spec["command"]),
                    args=[str(a) for a in (spec.get("args") or [])],
                    env={str(k): str(v) for k, v in (spec.get("env") or {}).items()},
                )
            )
    return configs


def _sanitize_ident(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "_", raw).strip("_") or "tool"


class MCPClientManager:
    """Manages connections and tool calls across configured MCP servers."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.configs: List[MCPServerConfig] = load_mcp_configs(self.workspace_root)
        self.tools: Dict[str, MCPToolSpec] = {}
        self.server_status: Dict[str, Dict[str, Any]] = {}
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    async def discover_all(self) -> List[MCPToolSpec]:
        self.tools.clear()
        self.server_status.clear()
        for cfg in self.configs:
            try:
                specs = await self._list_server_tools(cfg)
                for spec in specs:
                    self.tools[spec.qualified_name] = spec
                self.server_status[cfg.name] = {
                    "connected": True,
                    "transport": cfg.transport,
                    "tool_count": len(specs),
                    "tools": [s.remote_name for s in specs],
                }
            except Exception as exc:
                self.server_status[cfg.name] = {
                    "connected": False,
                    "transport": cfg.transport,
                    "tool_count": 0,
                    "error": str(exc)[:300],
                }
        return list(self.tools.values())

    async def _stdio_rpc(self, cfg: MCPServerConfig, requests: List[Dict[str, Any]], timeout: float = 15.0) -> List[Dict[str, Any]]:
        assert cfg.command
        env = dict(os.environ)
        env.update(cfg.env)
        proc = await asyncio.create_subprocess_exec(
            cfg.command,
            *cfg.args,
            cwd=str(self.workspace_root),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            payload = "\n".join(json.dumps(r) for r in requests) + "\n"
            stdout, _ = await asyncio.wait_for(proc.communicate(payload.encode("utf-8")), timeout=timeout)
            responses: List[Dict[str, Any]] = []
            for line in stdout.decode("utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    responses.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            return responses
        except asyncio.TimeoutError:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            raise TimeoutError(f"MCP stdio server '{cfg.name}' timed out after {timeout}s")

    async def _http_rpc(self, cfg: MCPServerConfig, body: Dict[str, Any], timeout: float = 15.0) -> Dict[str, Any]:
        assert cfg.url
        headers = {"Content-Type": "application/json", "Accept": "application/json", **cfg.headers}
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(cfg.url, headers=headers, json=body)
            resp.raise_for_status()
            return resp.json()

    async def _list_server_tools(self, cfg: MCPServerConfig) -> List[MCPToolSpec]:
        init_req = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "towiu-harness", "version": "1.2.0"},
            },
        }
        init_notif = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        list_id = self._next_id()
        list_req = {"jsonrpc": "2.0", "id": list_id, "method": "tools/list", "params": {}}

        if cfg.transport == "http":
            await self._http_rpc(cfg, init_req)
            resp = await self._http_rpc(cfg, list_req)
            raw_tools = (resp.get("result") or {}).get("tools") or []
        else:
            resps = await self._stdio_rpc(cfg, [init_req, init_notif, list_req])
            list_resp = next((r for r in resps if r.get("id") == list_id), {})
            raw_tools = (list_resp.get("result") or {}).get("tools") or []

        specs: List[MCPToolSpec] = []
        s_clean = _sanitize_ident(cfg.name)
        for t in raw_tools:
            rname = str(t.get("name") or "")
            if not rname:
                continue
            qname = f"mcp__{s_clean}__{_sanitize_ident(rname)}"
            specs.append(
                MCPToolSpec(
                    server_name=cfg.name,
                    remote_name=rname,
                    qualified_name=qname,
                    description=str(t.get("description") or f"MCP tool {rname} from {cfg.name}"),
                    input_schema=t.get("inputSchema") or {"type": "object", "properties": {}},
                )
            )
        return specs

    async def call_tool(self, qualified_name: str, arguments: Dict[str, Any]) -> str:
        spec = self.tools.get(qualified_name)
        if spec is None:
            return f"Error: Unknown MCP tool '{qualified_name}'"
        cfg = next((c for c in self.configs if c.name == spec.server_name), None)
        if cfg is None:
            return f"Error: MCP server '{spec.server_name}' is not configured"

        call_id = self._next_id()
        call_req = {
            "jsonrpc": "2.0",
            "id": call_id,
            "method": "tools/call",
            "params": {"name": spec.remote_name, "arguments": arguments},
        }
        if cfg.transport == "http":
            resp = await self._http_rpc(cfg, call_req, timeout=30.0)
        else:
            init_req = {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "towiu-harness", "version": "1.2.0"},
                },
            }
            init_notif = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            resps = await self._stdio_rpc(cfg, [init_req, init_notif, call_req], timeout=30.0)
            resp = next((r for r in resps if r.get("id") == call_id), {})

        if "error" in resp:
            return f"Error: MCP call failed: {resp['error']}"

        result = resp.get("result") or {}
        content = result.get("content") or []
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("text"):
                    parts.append(str(item["text"]))
                else:
                    parts.append(json.dumps(item))
            else:
                parts.append(str(item))
        output = "\n".join(parts) or json.dumps(result)
        if result.get("isError"):
            return f"Error: {output}"
        return output
