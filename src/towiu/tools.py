"""Tool definitions and safe execution engine for Pacy Harness.

Tool execution follows a waterfall, modeled on dsh's pipeline:
  pre-execute hooks (may reject)  →  policy guard (scope)  →  monotonic
  guards (read-only)  →  argument normalization  →  around-dispatch
  (timeout)  →  execute  →  post-execute hooks (may replace output)  →
  normalized ToolResult (failures are results, never exceptions).
"""

from __future__ import annotations

import asyncio
import inspect
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional
from pydantic import BaseModel, Field

from towiu.exec_world import ExecutionWorld, build_world


class ToolDefinition(BaseModel):
    name: str
    description: str
    parameters: Dict[str, Any]


class ToolResult(BaseModel):
    tool_name: str
    success: bool
    output: str
    error: Optional[str] = None
    duration_ms: int = 0
    metadata: Optional[Dict[str, Any]] = None


# Tools that never mutate workspace/browser state and can execute in parallel.
READ_ONLY_TOOL_NAMES = frozenset({
    "read_file",
    "open_file",
    "search_code",
    "list_directory",
    "go_to_definition",
    "find_references",
    "fetch_url",
    "web_search",
    "read_image",
})


# Hook signature: async (tool_name, arguments) -> Optional[ToolResult].
# Returning a ToolResult short-circuits the waterfall (pre) or replaces the
# final result (post). Returning None continues.
ToolHook = Callable[[str, Dict[str, Any], ToolResult], Awaitable[Optional[ToolResult]]]

DEFAULT_TOOL_TIMEOUT_SECONDS = 300


class ToolRegistry:
    """Registry managing agent tools, schema generation, and the execution waterfall."""

    def __init__(
        self,
        workspace_root: Path,
        policy: Optional[Any] = None,
        world: Optional[ExecutionWorld] = None,
        media_config: Optional[Any] = None,
        browser_manager: Optional[Any] = None,
        subagent_runner: Optional[Callable[..., Awaitable[str]]] = None,
        enable_diagnostics: bool = True,
    ):
        self.workspace_root = workspace_root.resolve()
        from towiu.permissions import AccessPolicy
        self.policy: AccessPolicy = policy or AccessPolicy.full_access()
        self.world = world or build_world(_world_config(workspace_root))
        self.media_config = media_config
        self.browser_manager = browser_manager
        self.subagent_runner = subagent_runner
        self.enable_diagnostics = enable_diagnostics
        self._tools: Dict[str, Callable] = {}
        self._schemas: List[ToolDefinition] = []
        self._tool_scopes: Dict[str, Any] = {}
        self._pre_hooks: List[ToolHook] = []
        self._post_hooks: List[ToolHook] = []
        self._register_default_tools()

    def register(self, name: str, description: str, parameters: Dict[str, Any], scope: Optional[Any] = None):
        def decorator(func: Callable):
            from towiu.permissions import AccessScope
            self._tools[name] = func
            self._schemas.append(ToolDefinition(name=name, description=description, parameters=parameters))
            self._tool_scopes[name] = scope or AccessScope.READ_FILES
            return func
        return decorator

    def add_hook(self, phase: str, hook: ToolHook) -> None:
        """Register a pre-execute or post-execute hook in the waterfall."""
        if phase == "pre":
            self._pre_hooks.append(hook)
        elif phase == "post":
            self._post_hooks.append(hook)
        else:
            raise ValueError(f"Unknown hook phase '{phase}' (use 'pre' or 'post')")

    def get_openai_tools(self) -> List[Dict[str, Any]]:
        """Return tools filtered by active AccessPolicy."""
        allowed_schemas = [
            schema for schema in self._schemas
            if self.policy.can_access(self._tool_scopes.get(schema.name))
        ]
        return [
            {
                "type": "function",
                "function": {
                    "name": schema.name,
                    "description": schema.description,
                    "parameters": schema.parameters,
                },
            }
            for schema in allowed_schemas
        ]

    def _resolve_path(self, rel_or_abs: str) -> Path:
        """Strictly validates and confines all file operations inside the workspace root."""
        p = Path(rel_or_abs)
        if p.is_absolute():
            resolved = p.resolve()
        else:
            resolved = (self.workspace_root / p).resolve()

        # Hard sandbox boundary check
        try:
            resolved.relative_to(self.workspace_root)
        except ValueError:
            raise PermissionError(
                f"Security Violation: Path '{rel_or_abs}' attempts to access files outside workspace sandbox '{self.workspace_root}'"
            )
        return resolved

    def _register_default_tools(self):
        from towiu.permissions import AccessScope

        @self.register(
            name="run_terminal_command",
            description="Run a shell or CLI command in the workspace. Supports bash / powershell.",
            parameters={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The exact command string to execute"},
                    "timeout_seconds": {"type": "integer", "description": "Maximum seconds before termination (default 120)"},
                },
                "required": ["command"],
            },
            scope=AccessScope.EXECUTE_TERMINAL,
        )
        async def run_terminal_command(command: str, timeout_seconds: int = 120) -> ToolResult:
            ret, out, err = await self.world.run(command, self.workspace_root, timeout_seconds=timeout_seconds)
            formatted = f"[Exit code: {ret}]\nSTDOUT:\n{out}\nSTDERR:\n{err}"
            if ret == 0:
                return ToolResult(tool_name="run_terminal_command", success=True, output=formatted)
            return ToolResult(
                tool_name="run_terminal_command",
                success=False,
                output=formatted,
                error=formatted,
            )

        @self.register(
            name="read_file",
            description="Read the contents of a file within the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to file"},
                    "start_line": {"type": "integer", "description": "Optional 1-based start line"},
                    "end_line": {"type": "integer", "description": "Optional 1-based end line"},
                },
                "required": ["path"],
            },
            scope=AccessScope.READ_FILES,
        )
        async def read_file(path: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> str:
            try:
                target = self._resolve_path(path)
            except PermissionError as pe:
                return f"Error: {pe}"

            if not target.exists():
                return f"Error: File '{path}' does not exist."
            if target.is_dir():
                return f"Error: '{path}' is a directory. Use list_directory instead."
            size = target.stat().st_size
            if size > 2_000_000:
                return f"Error: File '{path}' is too large ({size} bytes). Use open_file or search_code."
            raw = target.read_bytes()
            if b"\x00" in raw[:8192]:
                return f"Error: File '{path}' appears to be binary and cannot be read as text."
            try:
                lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
                if start_line is not None or end_line is not None:
                    s = max(1, start_line or 1) - 1
                    e = min(len(lines), end_line or len(lines))
                    sliced = [f"{i+1:4d} | {line}" for i, line in enumerate(lines[s:e], start=s)]
                    return "\n".join(sliced)
                return "\n".join([f"{i+1:4d} | {line}" for i, line in enumerate(lines)])
            except Exception as e:
                return f"Error reading file: {e}"

        @self.register(
            name="open_file",
            description="Agent-Computer Interface (ACI) windowed file reader. Displays up to 100 lines centered on line_number, preventing token blowup on large files.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path to file"},
                    "line_number": {"type": "integer", "description": "Center line number (1-based, default 1)"},
                    "window_size": {"type": "integer", "description": "Total lines to display around line_number (default 100)"},
                },
                "required": ["path"],
            },
            scope=AccessScope.READ_FILES,
        )
        async def open_file(path: str, line_number: int = 1, window_size: int = 100) -> str:
            try:
                target = self._resolve_path(path)
            except PermissionError as pe:
                return f"Error: {pe}"

            if not target.exists():
                return f"Error: File '{path}' does not exist."
            try:
                lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
                total = len(lines)
                half = window_size // 2
                start = max(1, line_number - half)
                end = min(total, start + window_size - 1)
                start = max(1, end - window_size + 1)
                sliced = [f"{i+1:4d} | {lines[i]}" for i in range(start - 1, end)]
                header = f"[{path} (lines {start}-{end} of {total})]"
                footer = f"[To scroll: call open_file('{path}', line_number={min(total, end + half)})]"
                return f"{header}\n" + "\n".join(sliced) + f"\n{footer}"
            except Exception as e:
                return f"Error opening file: {e}"

        @self.register(
            name="search_code",
            description="Search for a term or symbol across workspace files, returning exact line numbers and matches without token blowup.",
            parameters={
                "type": "object",
                "properties": {
                    "term": {"type": "string", "description": "String or symbol to search for"},
                    "path": {"type": "string", "description": "Subdirectory to restrict search (default .)"},
                    "max_results": {"type": "integer", "description": "Maximum matches to return (default 20)"},
                },
                "required": ["term"],
            },
            scope=AccessScope.READ_FILES,
        )
        async def search_code(term: str, path: str = ".", max_results: int = 20) -> str:
            import os
            import re
            try:
                search_root = self._resolve_path(path)
            except PermissionError as pe:
                return f"Error: {pe}"

            matches = []
            pattern = re.compile(re.escape(term), re.IGNORECASE)

            for dirpath, dirnames, filenames in os.walk(search_root):
                dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", ".venv", "__pycache__", ".next", ".sessions", ".towiu_meta"}]
                for fn in sorted(filenames):
                    if fn.endswith((".py", ".ts", ".tsx", ".js", ".json", ".md", ".html", ".css", ".yaml", ".yml", ".toml", ".rs", ".go")):
                        fp = Path(dirpath) / fn
                        try:
                            rel = str(fp.relative_to(self.workspace_root)).replace("\\", "/")
                            for idx, line in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                                if pattern.search(line):
                                    matches.append(f"{rel}:{idx}: {line.strip()[:100]}")
                                    if len(matches) >= max_results:
                                        break
                        except Exception:
                            continue
                    if len(matches) >= max_results:
                        break
                if len(matches) >= max_results:
                    break

            if not matches:
                return f"No matches found for '{term}'."
            return f"Found {len(matches)} match(es):\n" + "\n".join(matches)


        async def _format_diag_suffix(target: Path) -> str:
            if not self.enable_diagnostics:
                return ""
            from towiu.lsp_diagnostics import collect_file_diagnostics
            diags = await collect_file_diagnostics(target, self.workspace_root)
            if not diags:
                return ""
            return "\n[DIAGNOSTICS]:\n" + "\n".join(f"- {d}" for d in diags)

        @self.register(
            name="write_file",
            description="Write or overwrite a file with exact content.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to file"},
                    "content": {"type": "string", "description": "Complete file content"},
                },
                "required": ["path", "content"],
            },
            scope=AccessScope.WRITE_FILES,
        )
        async def write_file(path: str, content: str) -> str:
            try:
                target = self._resolve_path(path)
            except PermissionError as pe:
                return f"Error: {pe}"

            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            diag_note = await _format_diag_suffix(target)
            return f"Successfully wrote {len(content.encode('utf-8'))} bytes to {path}{diag_note}"

        @self.register(
            name="patch_file_content",
            description="Replace a target code block with fuzzy whitespace/indentation tolerance.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to target file"},
                    "old_str": {"type": "string", "description": "Exact or approximate code block to replace"},
                    "new_str": {"type": "string", "description": "New replacement code block"},
                },
                "required": ["path", "old_str", "new_str"],
            },
            scope=AccessScope.PATCH_FILES,
        )
        async def patch_file_content(path: str, old_str: str, new_str: str) -> str:
            from towiu.ast_editor import ASTCodeEditor
            try:
                target = self._resolve_path(path)
            except PermissionError as pe:
                return f"Error: {pe}"
            res = ASTCodeEditor.replace_block_fuzzy(target, old_str, new_str)
            if not res.success:
                return f"Error patching {path}: {res.error}"
            diag_note = await _format_diag_suffix(target)
            return f"Successfully patched {path} ({res.diff_stat}){diag_note}"

        @self.register(
            name="apply_unified_diff",
            description="Apply a standard unified diff patch (diff -u format) to a workspace file.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to file being patched"},
                    "patch_text": {"type": "string", "description": "Unified diff patch containing @@ hunks"},
                },
                "required": ["path", "patch_text"],
            },
            scope=AccessScope.PATCH_FILES,
        )
        async def apply_unified_diff(path: str, patch_text: str) -> str:
            from towiu.ast_editor import ASTCodeEditor
            target = self._resolve_path(path)
            res = ASTCodeEditor.apply_unified_diff(target, patch_text)
            if not res.success:
                return f"Error applying unified diff: {res.error}"
            diag_note = await _format_diag_suffix(target)
            return f"Successfully applied unified diff to {path} ({res.diff_stat}){diag_note}"

        @self.register(
            name="list_directory",
            description="List files and folders in a workspace directory.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative directory path (default .)"},
                },
            },
        )
        async def list_directory(path: str = ".") -> str:
            target = self._resolve_path(path)
            if not target.exists():
                return f"Error: Directory {path} does not exist."
            entries = []
            for item in sorted(target.iterdir()):
                prefix = "[DIR] " if item.is_dir() else "[FILE]"
                entries.append(f"{prefix} {item.name}")
            return "\n".join(entries) if entries else "(Empty directory)"

        @self.register(
            name="generate_image",
            description="Generate an image from a text prompt via the configured media backend "
                        "(SD WebUI txt2img or OpenAI-compatible images API) and save it in the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Image description / prompt"},
                    "width": {"type": "integer", "description": "Width (default 1024)"},
                    "height": {"type": "integer", "description": "Height (default 1024)"},
                    "output_filename": {"type": "string", "description": "Target filename e.g. output.png"},
                },
                "required": ["prompt"],
            },
            scope=AccessScope.GENERATE_MEDIA,
        )
        async def generate_image(prompt: str, width: int = 1024, height: int = 1024, output_filename: str = "generated.png") -> str:
            if not self.media_config:
                return "Error: no media provider configured (config.media)."
            try:
                target = self._resolve_path(output_filename)
                rel_out = str(target.relative_to(self.workspace_root)).replace("\\", "/")
            except PermissionError as pe:
                return f"Error: {pe}"
            from towiu.media import MediaClient
            res = await MediaClient(self.media_config).generate_image(
                self.workspace_root, prompt, width=width, height=height, output_filename=rel_out
            )
            if not res.success:
                return res.message
            return f"{res.message} You can reference it by relative path: {rel_out}"

        @self.register(
            name="generate_video",
            description="Generate a short video clip from a text prompt via the configured video backend "
                        "(CogVideoX-style async endpoint) and save it in the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Video motion and scene description"},
                    "duration_seconds": {"type": "integer", "description": "Duration in seconds (default 4)"},
                    "output_filename": {"type": "string", "description": "Target mp4 filename"},
                },
                "required": ["prompt"],
            },
            scope=AccessScope.GENERATE_MEDIA,
        )
        async def generate_video(prompt: str, duration_seconds: int = 4, output_filename: str = "generated.mp4") -> str:
            if not self.media_config:
                return "Error: no media provider configured (config.media)."
            try:
                target = self._resolve_path(output_filename)
                rel_out = str(target.relative_to(self.workspace_root)).replace("\\", "/")
            except PermissionError as pe:
                return f"Error: {pe}"
            from towiu.media import MediaClient
            res = await MediaClient(self.media_config).generate_video(
                self.workspace_root, prompt, duration_seconds=duration_seconds, output_filename=rel_out
            )
            if not res.success:
                return res.message
            return f"{res.message} You can reference it by relative path: {rel_out}"

        @self.register(
            name="read_image",
            description="Load a workspace image for vision input. The harness converts the result "
                        "into an image_url part attached to the conversation automatically.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path to the image file"},
                },
                "required": ["path"],
            },
            scope=AccessScope.READ_FILES,
        )
        async def read_image(path: str) -> str:
            import base64
            try:
                target = self._resolve_path(path)
            except PermissionError as pe:
                return f"Error: {pe}"
            if not target.exists():
                return f"Error: File '{path}' does not exist."
            suffix = target.suffix.lower().lstrip(".") or "png"
            mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp", "gif": "gif"}.get(suffix)
            if not mime:
                return f"Error: '{path}' is not a supported image type (png/jpg/webp/gif)."
            return f"data:image/{mime};base64,{base64.b64encode(target.read_bytes()).decode('ascii')}"

        @self.register(
            name="update_scratchpad",
            description="Read, overwrite, or append to the agent's persistent scratchpad (.towiu/scratchpad.md). "
                        "Use this for maintaining multi-step plans, checklists, hypotheses, and state notes "
                        "without cluttering the conversational context window.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["read", "write", "append"],
                        "description": "Operation to perform: 'read' view notes, 'write' overwrite, 'append' add lines",
                    },
                    "content": {
                        "type": "string",
                        "description": "Markdown content to write or append (required if action is 'write' or 'append')",
                    },
                },
                "required": ["action"],
            },
            scope=AccessScope.WRITE_FILES,
        )
        async def update_scratchpad(action: str = "read", content: str = "") -> str:
            scratchpad_dir = self.workspace_root / ".towiu"
            scratchpad_dir.mkdir(parents=True, exist_ok=True)
            scratchpad_file = scratchpad_dir / "scratchpad.md"

            if action == "read":
                if not scratchpad_file.exists():
                    return "(Scratchpad is currently empty)"
                return scratchpad_file.read_text(encoding="utf-8", errors="replace")
            elif action == "write":
                scratchpad_file.write_text(content or "", encoding="utf-8")
                return f"Successfully updated scratchpad ({len(content or '')} chars)."
            elif action == "append":
                existing = scratchpad_file.read_text(encoding="utf-8") if scratchpad_file.exists() else ""
                new_content = (existing + "\n" + (content or "")).strip() + "\n"
                scratchpad_file.write_text(new_content, encoding="utf-8")
                return f"Successfully appended to scratchpad."
            return f"Unknown action '{action}'"

        @self.register(
            name="go_to_definition",
            description="Locate where a symbol (function, class, type, interface, struct) is defined across the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Exact symbol identifier"},
                    "path": {"type": "string", "description": "Optional directory or file to scope search (default .)"},
                },
                "required": ["symbol"],
            },
            scope=AccessScope.READ_FILES,
        )
        async def go_to_definition(symbol: str, path: str = ".") -> str:
            from towiu.lsp_diagnostics import SymbolNavigator
            hits = SymbolNavigator(self.workspace_root).go_to_definition(symbol, path)
            if not hits:
                return f"No definitions found for '{symbol}'."
            return "\n".join(f"{h['file']}:{h['line']}: {h['snippet']}" for h in hits)

        @self.register(
            name="find_references",
            description="Find all references to a symbol across workspace source files.",
            parameters={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Exact symbol identifier"},
                    "path": {"type": "string", "description": "Optional directory or file to scope search (default .)"},
                },
                "required": ["symbol"],
            },
            scope=AccessScope.READ_FILES,
        )
        async def find_references(symbol: str, path: str = ".") -> str:
            from towiu.lsp_diagnostics import SymbolNavigator
            hits = SymbolNavigator(self.workspace_root).find_references(symbol, path)
            if not hits:
                return f"No references found for '{symbol}'."
            return "\n".join(f"{h['file']}:{h['line']}: {h['snippet']}" for h in hits)

        @self.register(
            name="fetch_url",
            description="Fetch a public HTTP/HTTPS web page or API endpoint and return readable Markdown/text.",
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http:// or https:// URL"},
                    "max_chars": {"type": "integer", "description": "Maximum characters to return (default 12000)"},
                },
                "required": ["url"],
            },
            scope=AccessScope.WEB_ACCESS,
        )
        async def fetch_url(url: str, max_chars: int = 12000) -> str:
            from towiu.web_tools import fetch_url_readable
            try:
                return await fetch_url_readable(url, max_chars=max_chars)
            except Exception as e:
                return f"Error fetching URL: {e}"

        @self.register(
            name="web_search",
            description="Search the web for documentation, APIs, error messages, or current references.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "max_results": {"type": "integer", "description": "Maximum results (default 5)"},
                },
                "required": ["query"],
            },
            scope=AccessScope.WEB_ACCESS,
        )
        async def web_search(query: str, max_results: int = 5) -> str:
            from towiu.web_tools import web_search_query
            try:
                return await web_search_query(query, max_results=max_results)
            except Exception as e:
                return f"Error searching web: {e}"

        def _get_browser() -> Any:
            if self.browser_manager is None:
                from towiu.browser import BrowserSessionManager
                self.browser_manager = BrowserSessionManager()
            return self.browser_manager

        def _format_browser_result(tool_name: str, state: Dict[str, Any], extra: str = "") -> ToolResult:
            elems = state.get("interactive_elements") or []
            elem_lines = [
                f"  - {e.get('tag')} {e.get('selector')}: {e.get('text')!r}"
                for e in elems[:15]
            ]
            logs = state.get("console_logs") or []
            net = state.get("network_errors") or []
            summary = [
                f"URL: {state.get('url', '')}",
                f"Title: {state.get('title', '')}",
            ]
            if extra:
                summary.append(extra)
            if net:
                summary.append(f"Network errors ({len(net)}): " + "; ".join(f"{n.get('status')} {n.get('url')}" for n in net[:5]))
            if logs:
                err_logs = [l for l in logs if l.get("level") in ("error", "pageerror")]
                if err_logs:
                    summary.append("Console errors: " + "; ".join(l.get("text", "")[:120] for l in err_logs[:5]))
            if elem_lines:
                summary.append("Interactive elements:\n" + "\n".join(elem_lines))
            return ToolResult(
                tool_name=tool_name,
                success=True,
                output="\n".join(summary),
                metadata={"browser_state": state},
            )

        @self.register(
            name="browser_navigate",
            description="Navigate the in-harness browser to a URL (including http://localhost dev servers) and capture DOM + screenshot + console/network errors.",
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Target http:// or https:// URL"},
                },
                "required": ["url"],
            },
            scope=AccessScope.BROWSER,
        )
        async def browser_navigate(url: str) -> ToolResult:
            state = await _get_browser().navigate(url)
            return _format_browser_result("browser_navigate", state)

        @self.register(
            name="browser_click",
            description="Click an element by CSS/Playwright selector in the in-harness browser.",
            parameters={
                "type": "object",
                "properties": {
                    "selector": {"type": "string", "description": "CSS or Playwright selector"},
                },
                "required": ["selector"],
            },
            scope=AccessScope.BROWSER,
        )
        async def browser_click(selector: str) -> ToolResult:
            state = await _get_browser().click(selector)
            return _format_browser_result("browser_click", state, f"Clicked: {selector}")

        @self.register(
            name="browser_type",
            description="Fill/type text into an input selector in the in-harness browser, optionally pressing Enter.",
            parameters={
                "type": "object",
                "properties": {
                    "selector": {"type": "string", "description": "CSS or Playwright selector"},
                    "text": {"type": "string", "description": "Text to enter"},
                    "submit": {"type": "boolean", "description": "Press Enter after typing (default false)"},
                },
                "required": ["selector", "text"],
            },
            scope=AccessScope.BROWSER,
        )
        async def browser_type(selector: str, text: str, submit: bool = False) -> ToolResult:
            state = await _get_browser().type_text(selector, text, submit=submit)
            return _format_browser_result("browser_type", state, f"Typed into {selector}")

        @self.register(
            name="browser_scroll",
            description="Scroll the in-harness browser viewport up or down.",
            parameters={
                "type": "object",
                "properties": {
                    "direction": {"type": "string", "enum": ["down", "up"], "description": "Scroll direction"},
                    "pixels": {"type": "integer", "description": "Pixels to scroll (default 600)"},
                },
            },
            scope=AccessScope.BROWSER,
        )
        async def browser_scroll(direction: str = "down", pixels: int = 600) -> ToolResult:
            state = await _get_browser().scroll(direction=direction, pixels=pixels)
            return _format_browser_result("browser_scroll", state, f"Scrolled {direction} {pixels}px")

        @self.register(
            name="browser_screenshot",
            description="Capture an updated screenshot and console/network snapshot of the active browser page.",
            parameters={
                "type": "object",
                "properties": {
                    "full_page": {"type": "boolean", "description": "Capture full scrollable page (default false)"},
                },
            },
            scope=AccessScope.BROWSER,
        )
        async def browser_screenshot(full_page: bool = False) -> ToolResult:
            state = await _get_browser().screenshot(full_page=full_page)
            return _format_browser_result("browser_screenshot", state, "Captured viewport screenshot")

        @self.register(
            name="browser_eval_js",
            description="Evaluate a JavaScript expression inside the active browser page for DOM inspection.",
            parameters={
                "type": "object",
                "properties": {
                    "expression": {"type": "string", "description": "JavaScript expression to evaluate"},
                },
                "required": ["expression"],
            },
            scope=AccessScope.BROWSER,
        )
        async def browser_eval_js(expression: str) -> ToolResult:
            state = await _get_browser().eval_js(expression)
            return _format_browser_result("browser_eval_js", state, f"Eval result: {state.get('eval_result')!r}")

        @self.register(
            name="spawn_subagent",
            description="Delegate a focused read-only research or verification task to an isolated child subagent with its own context window.",
            parameters={
                "type": "object",
                "properties": {
                    "task": {"type": "string", "description": "Clear task description for the subagent"},
                    "role": {"type": "string", "description": "Role label e.g. 'Codebase Explorer' or 'Test Analyst'"},
                    "max_iterations": {"type": "integer", "description": "Iteration budget (default 8)"},
                },
                "required": ["task"],
            },
            scope=AccessScope.SPAWN_SUBAGENTS,
        )
        async def spawn_subagent(task: str, role: str = "research", max_iterations: int = 8) -> str:
            if self.subagent_runner is None:
                return "Error: Subagent runner is not wired in this registry."
            return await self.subagent_runner(task=task, role=role, max_iterations=max(1, min(max_iterations, 15)))

    def register_mcp_tools(self, mcp_manager: Any) -> int:
        """Dynamically register discovered MCP server tools into this registry."""
        from towiu.permissions import AccessScope
        count = 0
        for qname, spec in (mcp_manager.tools or {}).items():
            if qname in self._tools:
                continue

            async def _mcp_caller(_qname: str = qname, **kwargs: Any) -> str:
                return await mcp_manager.call_tool(_qname, kwargs)

            self._tools[qname] = _mcp_caller
            self._schemas.append(
                ToolDefinition(
                    name=qname,
                    description=f"[MCP:{spec.server_name}] {spec.description}",
                    parameters=spec.input_schema or {"type": "object", "properties": {}},
                )
            )
            self._tool_scopes[qname] = AccessScope.EXECUTE_TERMINAL
            count += 1
        return count

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> ToolResult:
        """Run the full waterfall and always return a normalized ToolResult."""
        start_ts = time.monotonic()
        result = await self._waterfall(tool_name, dict(arguments or {}))
        result.duration_ms = int((time.monotonic() - start_ts) * 1000)
        return result

    async def _waterfall(self, tool_name: str, arguments: Dict[str, Any]) -> ToolResult:
        def _error(msg: str) -> ToolResult:
            return ToolResult(tool_name=tool_name, success=False, output="", error=msg)

        if tool_name not in self._tools:
            return _error(f"Unknown tool '{tool_name}'")

        # --- pre-execute hooks: may veto or short-circuit ---------------------
        for hook in self._pre_hooks:
            try:
                veto = await hook(tool_name, arguments, None)
            except Exception as e:
                return _error(f"Pre-execute hook failed: {e}")
            if veto is not None:
                return veto

        # --- policy guard (hard capability enforcement) -----------------------
        required_scope = self._tool_scopes.get(tool_name)
        if required_scope and not self.policy.can_access(required_scope):
            return _error(
                f"Permission Denied: Policy '{self.policy.name}' does not permit "
                f"'{required_scope.value}' (tool '{tool_name}')"
            )

        # --- argument normalization: malformed args become recoverable errors -
        func = self._tools[tool_name]
        try:
            bound_args = self._normalize_arguments(func, arguments)
        except TypeError as e:
            return _error(f"Malformed arguments for '{tool_name}': {e}")

        # --- around-dispatch: timeout guard -----------------------------------
        try:
            if inspect.iscoroutinefunction(func):
                raw = await asyncio.wait_for(
                    func(**bound_args), timeout=DEFAULT_TOOL_TIMEOUT_SECONDS
                )
            else:
                raw = await asyncio.wait_for(
                    asyncio.to_thread(func, **bound_args), timeout=DEFAULT_TOOL_TIMEOUT_SECONDS
                )
            if isinstance(raw, ToolResult):
                result = raw
            else:
                raw_str = str(raw)
                if raw_str.startswith("Error:") or raw_str.startswith("Error "):
                    result = ToolResult(tool_name=tool_name, success=False, output=raw_str, error=raw_str)
                else:
                    result = ToolResult(tool_name=tool_name, success=True, output=raw_str)
        except asyncio.TimeoutError:
            return _error(
                f"Tool '{tool_name}' exceeded {DEFAULT_TOOL_TIMEOUT_SECONDS}s and was terminated"
            )
        except PermissionError as e:
            return _error(str(e))
        except TypeError as e:
            return _error(f"Malformed arguments for '{tool_name}': {e}")
        except asyncio.CancelledError:
            raise  # cancellation must propagate, not masquerade as tool failure
        except Exception as e:
            return _error(f"{type(e).__name__}: {e}")

        # --- post-execute hooks: may accept, replace, or block -----------------
        for hook in self._post_hooks:
            try:
                replacement = await hook(tool_name, arguments, result)
            except Exception:
                continue  # a failing post-hook must not corrupt a good result
            if replacement is not None:
                result = replacement
                if not result.success:
                    return result
        return result

    def _normalize_arguments(self, func: Callable, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Filter unexpected keys; verify required keys exist; no silent coercion."""
        sig = inspect.signature(func)
        accepted = {
            name: param for name, param in sig.parameters.items()
            if param.kind in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY)
        }
        unknown = [k for k in arguments if k not in accepted]
        missing = [
            name for name, param in accepted.items()
            if param.default is param.empty and name not in arguments
        ]
        if missing:
            raise TypeError(f"missing required argument(s): {', '.join(missing)}")
        has_var_kw = any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values())
        if has_var_kw:
            return dict(arguments)
        # Unknown keys are dropped so a hallucinated parameter can't crash a
        # tool call; the model sees the successful result and self-corrects.
        return {k: v for k, v in arguments.items() if k in accepted}


def _world_config(workspace_root: Path):
    """Minimal config view for world selection when no HarnessConfig is given."""
    from towiu.config import HarnessConfig
    return HarnessConfig(workspace_root=str(workspace_root))
