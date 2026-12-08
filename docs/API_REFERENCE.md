# TOWIU Daemon API & Protocol Reference (`v1.2.0`)

> The TOWIU FastAPI daemon runs on port `8765` by default. All endpoints except `GET /health` enforce authentication when configured (`Authorization: Bearer <token>`, `X-Pacy-Token: <token>`, or `?token=<token>` for WebSockets/media streams).

---

## 1. Auth, Health & Configuration Endpoints

### `GET /health`
Public health probe returning daemon version, workspace path, active model, and endpoint:
```json
{
  "status": "healthy",
  "service": "Pacy Harness Daemon",
  "version": "1.2.0",
  "workspace": "/path/to/workspace",
  "model": "Qwen/Qwen2.5-Coder-32B-Instruct",
  "endpoint": "http://localhost:8000/v1"
}
```

### `GET /auth/verify`
Validates the caller's shared secret token or Supabase JWT:
```json
{
  "authenticated": true,
  "mode": "supabase",
  "email": "operator@pacylabs.xyz",
  "user_id": "uuid-..."
}
```

### `GET /config` & `POST /config`
Reads redacted configuration (`***` masks API keys and Supabase keys) or updates `base_url`, `api_key`, `model_name`, `workspace_root`, and `webhook_url`.

### `POST /discover-models` (and legacy `GET /discover-models`)
Queries any OpenAI-compatible provider live for available models. Prefer `POST /discover-models` with JSON body `{ "base_url": "...", "api_key": "..." }` so credentials stay out of query strings.

### `GET /user/settings` & `PUT /user/settings`
Reads or persists non-secret operator preferences (`default_policy`, `preferred_model_name`, `preferred_base_url`) to Pacy Labs Supabase `towiu_user_settings` when authenticated with a Supabase JWT (returns `"source": "local"` otherwise).

---

## 2. Agent Execution & Evaluation Endpoints

### `POST /turn`
Synchronous single-turn REST execution with optional BYOK model override (`custom_model`), `policy`, `require_approval`, and `session_id`.

### `POST /meta-solve`
Launches `RecursiveMetaHarness` (`k` capped at 1-4 concurrent candidate probes, optional `sequential_refine` across `refine_rounds` 1-4) and returns probe results + winning patch telemetry.

### `POST /evals/run` & `GET /evals/history`
Executes built-in harness suites (`suite`: `"control-plane"`, `"repro-ast"`, `"isolation"`) and, when authenticated with Supabase, records results to `towiu_eval_runs` (`GET /evals/history?limit=15`).

---

## 3. Git & Review Endpoints

All support optional `session_id` to scope operations to the session's isolated git worktree.

| Endpoint | Method | Description |
|---|---|---|
| `/git/diff?session_id=...` | `GET` | Unified diff, porcelain file list (`M`, `A`, `D`, `??`), active branch, and modified file count. |
| `/git/create-pr` | `POST` | Opens a GitHub PR via `gh` CLI or prepares a branch draft (`title`, `body`, `branch`, `session_id`). |
| `/git/discard-file` | `POST` | Reverts uncommitted modifications for a single file (`path`, `session_id`). |

---

## 4. Workspace File Service (`/ide` Support)

| Endpoint | Method | Description |
|---|---|---|
| `/files?path=.&session_id=...` | `GET` | Directory listing excluding build/env noise. |
| `/file?path=...&session_id=...` | `GET` | Read text file content safely within workspace root. |
| `/file` | `PUT` | Write updated file content (`{ "path", "content", "session_id" }`). |
| `/file/raw?path=...&session_id=...` | `GET` | Serve raw binary media/assets (images, audio, video, PDF, SVG) with MIME detection. |
| `/file/diff?path=...&session_id=...` | `GET` | Return `HEAD` original vs current working copy for side-by-side Monaco `DiffEditor`. |
| `/file/create` | `POST` | Create file or directory (`{ "path", "kind": "file" \| "dir", "content", "session_id" }`). |
| `/file/rename` | `POST` | Rename or move entry (`{ "old_path", "new_path", "session_id" }`). |
| `/file?path=...&session_id=...` | `DELETE` | Delete file or directory safely inside workspace bounds. |
| `/files/search?q=...&session_id=...` | `GET` | Quick file finder (`Ctrl+P` backend). |
| `/files/grep?q=...&session_id=...` | `GET` | Workspace code search returning matching file paths, line numbers, and snippets. |

---

## 5. MCP & In-Harness Browser Endpoints

### `GET /mcp/servers?session_id=...`
Discovers `.mcp.json` MCP servers and returns live connection status plus registered tool schemas.

### `GET /browser/state?session_id=...`
Returns latest captured viewport state (`active`, `url`, `title`, `screenshot_b64`, `console_logs`, `network_errors`).

### `POST /browser/action`
Controls the session Playwright browser cleanly within workspace/SSRF policies:
```json
{
  "action": "navigate",
  "url": "http://localhost:3000",
  "session_id": "session_alpha"
}
```
Supported `action` values: `"navigate"`, `"click"` (`selector`), `"type"` (`selector`, `text`, `submit`), `"scroll"` (`direction`, `pixels`), `"screenshot"` (`full_page`).

---

## 6. Agent WebSocket Streams (`/ws`, `/ws/meta`)

Connect to `ws://<daemon_host>:8765/ws?token=<token>`.

### Client Actions
- `chat`: `{ "action": "chat", "messages": [...], "max_iterations": 25, "policy": "full_access", "require_approval": true, "resume": false, "session_id": "...", "byok": {...} }`
- `steer`: `{ "action": "steer", "content": "..." }`
- `annotate`: `{ "action": "annotate", "target_index": 3, "target_kind": "assistant_message", "excerpt": "...", "note": "..." }`
- `approval_response`: `{ "action": "approval_response", "call_id": "...", "approved": true }`
- `cancel`: `{ "action": "cancel" }`

### Server Events
| Event Type | Purpose |
|---|---|
| `session_started` | Confirms `session_id`, `resumed`, and historical `events` if resuming. |
| `reasoning_delta` | Streaming reasoning/thinking tokens emitted before tool calls or reply. |
| `assistant_delta` / `assistant_message` | Streaming tokens and finalized assistant responses (with optional `reasoning` trace). |
| `tool_call_start` / `tool_call_end` | Dispatched tool name/arguments and execution output/status. |
| `usage_update` | Live token telemetry (`prompt_tokens`, `completion_tokens`, `cached_tokens`, `context_window`, `utilization_pct`). |
| `browser_state` | Live Playwright screenshot (`screenshot_b64`), URL, title, console, and network errors. |
| `turn_checkpoint` / `checkpoint_turn` | Per-turn snapshot index usable with `POST /session/revert`. |
| `subagent_start` / `subagent_end` | Delegated worker status (`role`, `task`, `summary`). |
| `steer_queued` / `steer_injected` | Mid-run operator steer lifecycle. |
| `annotation_added` | Persisted inline annotation pinned to an `assistant_message` or `tool_call_end` event. |
| `follow_up_queued` / `follow_up_started` | Queued follow-up task lifecycle. |
| `approval_request` | High-impact tool confirmation prompt with blast-radius `impact` metadata. |
| `context_compacted` | Token count transition (`tokens_before`, `tokens_after`). |
| `turn_complete` / `complete` / `error` | Completion, queue drain, and error notifications. |

Meta-Harness streaming progress is exposed over `ws://<daemon_host>:8765/ws/meta?token=<token>`.

---

## 7. Web PTY Terminal Protocol (`/ws/terminal`)

Connect to `ws://<daemon_host>:8765/ws/terminal?token=<token>&session_id=<session_id>`.

Uses ConPTY (`pywinpty`) on Windows and `pty.openpty()` on Unix, rooted at the workspace or session worktree:
- **Client -> Server**:
  - `{ "type": "input", "data": "pytest\r" }`
  - `{ "type": "resize", "cols": 120, "rows": 32 }`
  - `{ "type": "eof" }`
- **Server -> Client**:
  - `{ "type": "output", "data": "..." }`
  - `{ "type": "exit", "code": 0 }`

---

## 8. Session Lifecycle & Time-Travel Endpoints

| Endpoint | Method | Description |
|---|---|---|
| `/sessions` | `GET` | List sessions under `.sessions/` with metadata and status. |
| `/sessions` | `POST` | Create a new session (`title`, `worktree`, `branch`), mirrored to Supabase if authenticated. |
| `/session/fork` | `POST` | Fork a session at `event_index` with optional `new_prompt`. |
| `/session/revert` | `POST` | Revert workspace files back to `turn_index` (`{ "turn_index": 2, "session_id": "..." }`). |
