# TOWIU Architecture & Engine Design

> **TOWIU (`v1.2.0`)** is an autonomous, stateful engineering agent harness developed by **Pacy Labs** ([pacylabs.xyz](https://pacylabs.xyz)). It pairs stateful cognitive control mechanisms (EvidenceGraph, Strategic Forgetting, streaming backward revision) with December-2026 frontier capabilities (in-harness Playwright browser, MCP client, LSP-lite diagnostics, parallel read-only tools, ConPTY/PTY terminal, and Supabase Auth + RLS persistence).

---

## 1. High-Level System Architecture

```mermaid
flowchart TD
    subgraph ClientLayer["Operator Control Surfaces (Next.js 16 & Desktop)"]
        WebConsole["Console (/)<br/>Stream, ReviewDiffPanel, LiveBrowserPane, ApprovalGate"]
        IDE["Monaco IDE (/ide)<br/>DiffEditor, Quick Open, Grep, Rich Previews"]
        WebTerminal["PTY Terminal (/terminal)<br/>xterm.js + Resize Protocol"]
        Palette["Command Palette (Ctrl+K)<br/>& Arena/Evals/Settings/Login"]
    end

    subgraph ServiceLayer["Daemon Boundary (FastAPI v1.2.0 :8765)"]
        Auth["Auth Dependency<br/>(HMAC Token / Supabase JWT)"]
        WS_Worker["Async /ws Worker<br/>(Steer & Follow-Up Queues)"]
        PTYShell["PTYShellSession (/ws/terminal)<br/>(ConPTY pywinpty / Unix pty)"]
        REST_Routes["REST API<br/>(/git/*, /files*, /browser/*, /mcp/*, /evals/*, /session/revert)"]
    end

    subgraph EngineLayer["TOWIU Cognitive & Tool Engine (src/towiu)"]
        Loop["AgentEngine Execution Loop<br/>(Parallel Read-Only Tools & spawn_subagent)"]
        EvidenceGraph["EvidenceGraph & ContextCompactor<br/>(Tool-Call-Safe Compaction)"]
        Checkpoints["TurnCheckpointStore & Strategic Forgetting"]
        BrowserMgr["BrowserSessionManager<br/>(Playwright + Console/Network Telemetry)"]
        MCP["MCPClientManager (.mcp.json)<br/>& SymbolNavigator / Diagnostics"]
        WebTools["SSRF-Safe Web Fetch & Search"]
    end

    subgraph SwarmLayer["Meta-Harness & Persistence"]
        MetaHarness["RecursiveMetaHarness & GitSwarm<br/>(Read-Only Planner/Critic Probes)"]
        ExperientialMem["ExperientialMemoryStore (ReHarness)"]
        SupabaseDB["SupabaseStore (PostgREST + RLS)<br/>& Local .sessions JSONL"]
    end

    subgraph HostLayer["Execution Worlds"]
        ProcessRunner["HardenedProcessRunner (Process Tree Kill)"]
        Sandboxes["DockerWorld / PersistentDockerWorld / RemoteWorld"]
        SWEBench["SWE-bench Docker Evaluator"]
        LLM["OpenAI-Compatible LLM Endpoints"]
    end

    WebConsole <-->|ws://:8765/ws| Auth
    WebTerminal <-->|ws://:8765/ws/terminal| PTYShell
    WebConsole & IDE -->|HTTP + Bearer Auth| REST_Routes
    Auth --> WS_Worker
    WS_Worker --> Loop

    Loop <--> EvidenceGraph
    Loop <--> Checkpoints
    Loop <--> BrowserMgr
    Loop <--> MCP
    Loop <--> WebTools
    Loop <--> ProcessRunner
    Loop <--> Sandboxes
    Loop <--> LLM

    MetaHarness <--> ExperientialMem
    REST_Routes --> SupabaseDB
    WS_Worker --> SupabaseDB
```

---

## 2. Core Cognitive Mechanisms

### A. LongHarness `EvidenceGraph` & `ContextCompactor` (`src/towiu/memory.py`)
- **Grounded Evidence Nodes**: Records `target_file`, `symbol_or_scope`, and `fact` with lifecycle statuses (`ACTIVE`, `OUTDATED`, `REFUTED`, `VERIFIED`).
- **Segment-Aware Path Invalidation**: Updating a file only invalidates nodes matching that exact workspace-relative path (avoiding false positives across similarly named files).
- **Tool-Call-Safe Compaction**: `ContextCompactor.compact_conversation` preserves atomic `assistant(tool_calls)` -> `tool` response groups so LLM message histories remain protocol-valid after token pruning.

### B. Strategic Forgetting & Per-Turn Checkpoints (`src/towiu/checkpoints.py`)
- **`WorkspaceCheckpoint`**: Atomic snapshots ignoring `.git`, `.venv`, and `node_modules` enable epochal rollbacks when an iteration budget fails to make verification progress.
- **`TurnCheckpointStore`**: Records per-turn snapshots during live sessions so operators can revert workspace edits cleanly via `POST /session/revert`.

### C. ReHarness Memory & GitSwarm Probes (`src/towiu/meta_harness.py`, `src/towiu/swarm.py`)
- **Streaming Backward Revision**: `ExperientialMemoryStore` adjusts lesson utility scores based on verified outcomes and prunes persistently harmful heuristics.
- **GitSwarm Isolation**: Runs parallel candidate harnesses in isolated `.towiu_meta/worktrees/` directories, defaults planner/critic loops to `AccessPolicy.read_only()`, copies `.pacy_repro` gates into probes, propagates deletions safely with rollback protection, and scores candidates contrastively.

---

## 3. December-2026 Capabilities

### A. In-Harness Playwright Browser (`src/towiu/browser.py`)
- **`BrowserSessionManager`**: Manages per-session headless Playwright pages (Chromium with Edge/Chrome channel fallback) exposed both as agent tools and REST controls (`/browser/state`, `/browser/action`).
- **Real-Time Telemetry**: Captures base64 viewport PNGs, console logs, and failed network responses, pushing `browser_state` events over `/ws` and closing browsers cleanly on WebSocket disconnect and FastAPI `_lifespan` shutdown.

### B. MCP Client, LSP-Lite & Polyglot RepoMap (`src/towiu/mcp_client.py`, `src/towiu/lsp_diagnostics.py`, `src/towiu/repomap.py`)
- **Model Context Protocol**: Discovers stdio and HTTP JSON-RPC 2.0 MCP servers configured in `.mcp.json` and exposes status/tools on `GET /mcp/servers`.
- **Diagnostics & Symbol Navigation**: `collect_file_diagnostics` and `SymbolNavigator` inspect edited files, paired with a polyglot `RepoMap` covering `.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.go`, and `.rs`.

### C. Parallel Read-Only Tools, Subagents & SSRF-Safe Web (`src/towiu/agent.py`, `src/towiu/web_tools.py`)
- **`spawn_subagent`**: Forks focused sub-tasks inside bounded worker loops without polluting the parent scratchpad.
- **Parallel Read-Only Dispatch**: Concurrent tool execution when the model requests multiple read-only actions in one turn, wrapped in `_await_cancellable`.
- **Web Access**: `fetch_url_readable` validates destination IPs against private/loopback/link-local ranges before fetching.

---

## 4. Security, PTY Terminal & Pacy Labs Supabase

- **Authentication (`src/towiu/auth.py`)**: Constant-time `hmac.compare_digest` shared token verification and bounded-cache Supabase JWT validation (`get_auth_token` / `verify_auth`).
- **Execution Isolation (`src/towiu/process.py`, `src/towiu/exec_world.py`)**: Process-group tree termination (`_terminate_tree`), `HardenedProcessRunner.run_argv`, SSH-quoted `RemoteWorld`, Windows-safe `DockerWorld`, and persistent `PersistentDockerWorld` containers cleaned up on daemon shutdown.
- **Full-PTY Terminal (`src/towiu/pty_shell.py`)**: `/ws/terminal` spawns ConPTY via `pywinpty` on Windows and `pty.openpty()` on Unix (with pipe fallback) and handles `resize` messages dynamically.
- **Supabase Persistence (`src/towiu/supabase_db.py`, `supabase/migrations/20261202000000_towiu_pacy_labs_schema.sql`)**: Optional RLS-protected tables (`towiu_sessions`, `towiu_eval_runs`, `towiu_user_settings`) queried via the caller's Supabase JWT over PostgREST.
