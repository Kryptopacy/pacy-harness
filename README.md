# TOWIU — Autonomous & Human-in-the-Loop Engineering Harness

> **TOWIU** (`v1.2.0`) is an autonomous, stateful multi-modal engineering agent harness developed by [Pacy Labs](https://pacylabs.xyz). Built for local workspaces, cloud GPU compute, benchmark evaluations (SWE-bench), and real-time human-in-the-loop operator steering.

---

## Architecture Overview

TOWIU unifies two complementary layers of autonomous intelligence:

1. **Autonomous Cognitive & Tool Engine (`src/towiu`)**:
   - **LongHarness `EvidenceGraph`**: Stateful evidence-conclusion tracking with segment-aware staleness detection and tool-call-safe context compaction.
   - **Strategic Forgetting & Per-Turn Checkpoints**: Epochal resets paired with atomic `WorkspaceCheckpoint` and per-turn `TurnCheckpointStore` workspace revert (`/session/revert`).
   - **ReHarness Experiential Memory & GitSwarm (`Harness²`)**: Streaming backward revision scoring lessons against test outcomes, plus parallel Git worktree candidate probes (`AccessPolicy.read_only()` planner/critic) and contrastive merge gates.
   - **Parallel Read-Only Execution & Subagents**: Concurrent execution for read-only tool calls, cancellable awaits, and delegated `spawn_subagent` worker loops.
   - **In-Harness Playwright Browser & Web Tools**: Live browser navigation, click/type/scroll, base64 screenshot telemetry, console/network error capture (`src/towiu/browser.py`), and SSRF-guarded URL fetch/search (`src/towiu/web_tools.py`).
   - **MCP Client & LSP-Lite Diagnostics**: Auto-discovery of `.mcp.json` servers (stdio and HTTP JSON-RPC 2.0) via `MCPClientManager`, file syntax/lint diagnostics (`lsp_diagnostics.py`), and polyglot `RepoMap` symbol extraction (`.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.go`, `.rs`).
   - **Hardened Execution Sandboxes**: `HardenedProcessRunner`, `PersistentDockerWorld`, `DockerWorld`, `RemoteWorld` (SSH-quoted), and SWE-bench Docker evaluation.
   - **Pacy Labs Supabase Auth & Persistence**: Optional Supabase JWT verification (`auth.py`) and RLS-protected storage for sessions, eval runs, and user settings (`supabase_db.py`).

2. **Human-in-the-Loop (HITL) Control Plane (`ui/` — Next.js 16)**:
   - **Modular Operator Console (`/`)**: Real-time token & tool stream, extracted `ReviewDiffPanel`, `LiveBrowserPane` (Playwright & iframe modes), `ApprovalGate` blast-radius confirmation, context utilization telemetry, and per-turn workspace revert.
   - **Mid-Run Steering (`Ctrl+Enter` / `Cmd+Enter`) & Follow-Up Queue**: Inject directives into active loops or queue sequential tasks.
   - **AI Output Annotations & Referencing (`OutputAnnotator`)**: Highlight or pin notes on any assistant message or tool result and attach structured `@Ref` quotes straight into prompts or mid-run steers.
   - **Embedded Monaco IDE (`/ide`)**: Workspace tree CRUD (`create`, `rename`, `delete`), `Ctrl+P` quick file finder, workspace grep, side-by-side Monaco `DiffEditor`, and rich previews (Markdown, SVG, HTML, image/audio/video/PDF).
   - **Full-PTY Web Terminal (`/terminal`)**: Persistent PTY shell backed by ConPTY (`pywinpty`) on Windows and `pty.openpty()` on Unix with terminal resize events.
   - **Command Palette (`Ctrl+K`) & Dedicated Views**: Quick navigation across `/`, `/ide`, `/terminal`, `/evals`, `/meta`, `/settings`, and `/login`.

---

## Documentation

| Document | Focus |
|---|---|
| [Architecture & Engine Design](docs/ARCHITECTURE.md) | System diagram, EvidenceGraph, Strategic Forgetting, Browser/MCP/LSP-lite, PTY shell, and Supabase RLS persistence. |
| [HITL Operator Guide](docs/HITL_GUIDE.md) | Step-by-step guide for mid-run steering, task queueing, diff reviews, and PR creation. |
| [API & Protocol Reference](docs/API_REFERENCE.md) | REST endpoints, WebSocket streams (`/ws`, `/ws/meta`), PTY terminal protocol (`/ws/terminal`), and ACI/browser tools. |

---

## Quickstart

### Prerequisites
- Python `>= 3.14` (managed via [`uv`](https://github.com/astral-sh/uv))
- Node.js `>= 20` & npm (for the Next.js 16 console)
- Git & optional GitHub CLI (`gh`) for PR creation; optional Playwright browser runtime

### 1. Configure Environment (Optional)

Copy `.env.example` to `.env` to configure a shared daemon secret (`PACY_SECRET_TOKEN`), Pacy Labs Supabase credentials (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`), optional multi-tenant per-user workspace isolation (`TOWIU_MULTI_TENANT=true`), and default model endpoint/API key. Apply the RLS migration in `supabase/migrations/20261202000000_towiu_pacy_labs_schema.sql` if using Supabase storage.

### 2. Launch the Backend Daemon

```bash
uv sync
uv run towiu
```
The daemon listens on `http://0.0.0.0:8765` with WebSockets at `ws://localhost:8765/ws` and `/ws/terminal`.

### 3. Launch the Web Console (Next.js 16)

```bash
cd ui
npm install
npm run dev
```
Open [http://localhost:3000](http://localhost:3000) to access the operator console.

---

## Testing & Verification

```bash
# Backend suite (pytest + Playwright UI E2E)
uv run pytest -q

# Frontend checks
cd ui
npx tsc --noEmit
npm run lint
npm run build
```

---

## Cloud Deployment

Deploy with Docker Compose (`docker-compose.yml`):

```bash
docker compose up -d --build
```
- **Next.js Console**: port `3000`
- **FastAPI Daemon**: port `8765`

---

## License & Attribution

Developed by **Pacy Labs**. Need custom enterprise agent harnesses or compute architectures? [Build With Us](https://pacylabs.xyz/build-with-us).
