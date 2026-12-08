"""FastAPI Remote Server and WebSocket streaming daemon for TOWIU."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import Depends, FastAPI, Response, WebSocket, WebSocketDisconnect, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from towiu.agent import AgentEngine
from towiu.auth import AuthResult, authorize
from towiu.config import HarnessConfig, ModelProviderConfig, load_config
from towiu.permissions import AccessPolicy
from towiu.memory import ExperientialMemoryStore
from towiu.files import WorkspaceFiles, resolve_in_workspace
from towiu.sessions import SessionLog, open_session, sessions_root


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    try:
        yield
    finally:
        # Cleanly shut down any active headless browser sessions and persistent sandboxes.
        for mgr in list(_browser_sessions.values()):
            try:
                await mgr.close()
            except Exception:
                pass
        _browser_sessions.clear()
        if hasattr(engine.tools.world, "close"):
            try:
                await engine.tools.world.close()
            except Exception:
                pass


app = FastAPI(
    title="TOWIU Daemon",
    description="Autonomous Agent Orchestrator & Remote Gateway by Pacy Labs",
    version="1.2.0",
    lifespan=_lifespan,
)

config: HarnessConfig = load_config()

# CORS origins are explicit (never "*") while credentials are enabled.
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _user_base_workspace(auth: Optional[AuthResult] = None) -> Path:
    """Resolve the base workspace directory, optionally isolated per Supabase user."""
    base = Path(config.workspace_root).resolve()
    if config.multi_tenant_workspaces and auth is not None and auth.mode == "supabase" and auth.user_id:
        safe_uid = "".join(c for c in auth.user_id if c.isalnum() or c in "-_")[:64]
        if safe_uid:
            user_ws = (base / ".users" / safe_uid).resolve()
            user_ws.mkdir(parents=True, exist_ok=True)
            return user_ws
    return base


def _memory_store(base_root: Optional[Path] = None) -> ExperientialMemoryStore:
    """Shared streaming lesson store for the configured workspace.

    Every engine path (module-level, REST turns, WS sessions) reads/writes
    the same bank, so lessons learned anywhere transfer everywhere
    (ReHarness continual learning across sessions).
    """
    return ExperientialMemoryStore.for_workspace(base_root or config.workspace_root)


def get_session_workspace(
    session_id: Optional[str] = None,
    base_root: Optional[Path] = None,
) -> Path:
    """Returns the isolated worktree directory for session_id if configured, or base workspace."""
    base = (base_root or Path(config.workspace_root)).resolve()
    if not session_id:
        return base
    safe_id = "".join(c for c in session_id if c.isalnum() or c in "-_")[:64]
    if not safe_id:
        return base
    log = SessionLog(sessions_root(base) / safe_id)
    meta = log.load_meta()
    wt = meta.get("worktree_path")
    if wt and Path(wt).exists():
        return Path(wt)
    return base


engine: AgentEngine = AgentEngine(config, memory_store=_memory_store())
_browser_sessions: Dict[str, Any] = {}


def get_browser_manager(session_id: Optional[str] = None, auth: Optional[AuthResult] = None):
    from towiu.browser import BrowserSessionManager
    uid_prefix = (
        f"{auth.user_id}:"
        if config.multi_tenant_workspaces and auth is not None and auth.user_id
        else ""
    )
    key = f"{uid_prefix}{session_id or '__default__'}"
    mgr = _browser_sessions.get(key)
    if mgr is None:
        mgr = BrowserSessionManager()
        _browser_sessions[key] = mgr
    return mgr


def build_policy(policy_name: str, require_approval: bool) -> AccessPolicy:
    if policy_name == "read_only":
        return AccessPolicy.read_only()
    if policy_name == "full_access":
        policy = AccessPolicy.full_access()
    else:
        policy = AccessPolicy.safe_coding()
    policy.require_human_confirmation_for_commands = require_approval
    return policy


class RunTurnRequest(BaseModel):
    messages: List[Dict[str, Any]]
    max_iterations: int = 25
    custom_model: ModelProviderConfig | None = None
    policy: str = "safe_coding"
    require_approval: bool = True
    session_id: Optional[str] = None


class ConfigUpdateRequest(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    model_name: str | None = None
    workspace_root: str | None = None
    webhook_url: str | None = None


class ForkSessionRequest(BaseModel):
    session_id: str
    event_index: Optional[int] = None
    new_prompt: Optional[str] = None


class CreateSessionRequest(BaseModel):
    title: Optional[str] = None
    worktree: bool = False
    branch: Optional[str] = None


class DiscoverModelsRequest(BaseModel):
    base_url: str
    api_key: str = "EMPTY"


class EvalRunRequest(BaseModel):
    suite: str = "control-plane"


class UserSettingsRequest(BaseModel):
    default_policy: str = "full_access"
    preferred_model_name: Optional[str] = None
    preferred_base_url: Optional[str] = None


def _safe_config_dump() -> Dict[str, Any]:
    """Return config with sensitive credentials redacted."""
    data = config.model_dump()
    if data.get("secret_token"):
        data["secret_token"] = "***"
    if data.get("supabase_anon_key"):
        data["supabase_anon_key"] = "***"
    dm = data.get("default_model")
    if isinstance(dm, dict) and dm.get("api_key") and dm["api_key"] != "EMPTY":
        dm["api_key"] = "***"
    return data


async def require_rest_auth(
    token: Optional[str] = None,
    x_pacy_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
) -> AuthResult:
    """FastAPI dependency enforcing REST auth across all protected routes."""
    auth = await _rest_authorized(token, x_pacy_token, authorization)
    if not auth.authenticated:
        raise HTTPException(status_code=401, detail=auth.reason or "Unauthorized")
    return auth


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "Pacy Harness Daemon",
        "version": app.version,
        "workspace": config.workspace_root,
        "model": config.default_model.model_name,
        "endpoint": config.default_model.base_url,
    }


@app.get("/auth/verify")
async def verify_auth(auth: AuthResult = Depends(require_rest_auth)):
    """Verify the caller's token/JWT before redirecting from /login."""
    return {
        "authenticated": True,
        "mode": auth.mode,
        "email": auth.email,
        "user_id": auth.user_id,
    }


@app.get("/config")
async def get_config(_: AuthResult = Depends(require_rest_auth)):
    return _safe_config_dump()


@app.get("/discover-models")
async def discover_models(
    base_url: str,
    api_key: str = "EMPTY",
    _: AuthResult = Depends(require_rest_auth),
):
    """Queries any provider live (legacy GET; prefer POST /discover-models to avoid secret-in-URL)."""
    from towiu.discovery import DynamicModelRegistry
    models = await DynamicModelRegistry.fetch_live_models(base_url, api_key)
    return {"models": [m.model_dump() for m in models]}


@app.post("/discover-models")
async def discover_models_post(
    req: DiscoverModelsRequest,
    _: AuthResult = Depends(require_rest_auth),
):
    """Queries any provider live with credentials sent safely in the JSON body."""
    from towiu.discovery import DynamicModelRegistry
    models = await DynamicModelRegistry.fetch_live_models(req.base_url, req.api_key)
    return {"models": [m.model_dump() for m in models]}


@app.post("/config")
async def update_config(
    req: ConfigUpdateRequest,
    _: AuthResult = Depends(require_rest_auth),
):
    global config, engine
    if req.base_url:
        config.default_model.base_url = req.base_url
    if req.api_key and req.api_key != "***":
        config.default_model.api_key = req.api_key
    if req.model_name:
        config.default_model.model_name = req.model_name
    if req.workspace_root:
        config.workspace_root = req.workspace_root
    if req.webhook_url is not None:
        config.webhook_url = req.webhook_url

    # Reinitialize engine
    engine = AgentEngine(config, memory_store=_memory_store())
    return {"status": "updated", "config": _safe_config_dump()}


@app.get("/sessions")
async def get_sessions(auth: AuthResult = Depends(require_rest_auth)):
    """List historical and active sessions for the sessions rail."""
    from towiu.sessions import list_sessions
    return {"status": "ok", "sessions": list_sessions(_user_base_workspace(auth))}


@app.post("/sessions")
async def create_session_endpoint(
    req: CreateSessionRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Creates a new session, optionally bound to an isolated git worktree branch."""
    base_ws = _user_base_workspace(auth)
    sid, log = open_session(base_ws)
    branch = req.branch
    worktree_path = None
    if req.worktree:
        try:
            branch = req.branch or f"session/{sid}"
            wt_dir = base_ws / ".towiu_meta" / "worktrees" / sid
            wt_dir.parent.mkdir(parents=True, exist_ok=True)
            chk_proc = await asyncio.create_subprocess_exec(
                "git", "rev-parse", "HEAD",
                cwd=str(base_ws),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await chk_proc.communicate()
            if chk_proc.returncode != 0:
                init_commit = await asyncio.create_subprocess_exec(
                    "git", "commit", "--allow-empty", "-m", "chore: initialize repo for TOWIU harness",
                    cwd=str(base_ws),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await init_commit.communicate()

            proc = await asyncio.create_subprocess_exec(
                "git", "worktree", "add", str(wt_dir), "-b", branch,
                cwd=str(base_ws),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await proc.communicate()
            if proc.returncode == 0:
                worktree_path = str(wt_dir)
        except Exception:
            pass

    title = req.title or f"Session {sid}"
    log.save_meta({
        "session_id": sid,
        "title": title,
        "branch": branch,
        "worktree_path": worktree_path,
    })

    # Mirror session metadata to Pacy Labs Supabase when authenticated via Supabase JWT
    if auth.mode == "supabase" and auth.token and auth.user_id:
        from towiu.supabase_db import SupabaseStore
        store = SupabaseStore.from_config(config)
        if store is not None:
            asyncio.create_task(
                store.upsert_session(
                    user_jwt=auth.token,
                    user_id=auth.user_id,
                    session_id=sid,
                    title=title,
                    branch=branch,
                    workspace_root=config.workspace_root,
                    policy=config.default_policy,
                )
            )

    return {
        "status": "created",
        "session_id": sid,
        "branch": branch,
        "worktree_path": worktree_path,
    }


@app.post("/session/fork")
async def fork_session_endpoint(
    req: ForkSessionRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Time-travel forks an existing session from a turn/checkpoint into a new session."""
    from towiu.sessions import fork_session
    child_id, _ = fork_session(
        _user_base_workspace(auth),
        req.session_id,
        event_index=req.event_index,
        new_prompt=req.new_prompt,
    )
    return {
        "status": "forked",
        "child_session_id": child_id,
        "parent_session_id": req.session_id,
        "event_index": req.event_index,
    }


@app.get("/byos/agents")
async def get_byos_agents(_: AuthResult = Depends(require_rest_auth)):
    """Discovers installed external CLI agents (Claude Code, Codex, OpenCode)."""
    from towiu.byos import BYOSAdapter
    return {"agents": BYOSAdapter.discover_installed_agents()}


@app.get("/tunnel/instructions")
async def get_tunnel_info(_: AuthResult = Depends(require_rest_auth)):
    """Returns instructions and availability for Cloudflare Tunnel and Tailscale."""
    from towiu.tunnel import get_tunnel_instructions
    import shutil
    has_cf = shutil.which("cloudflared") is not None
    has_ts = shutil.which("tailscale") is not None
    return {
        "cloudflared_installed": has_cf,
        "tailscale_installed": has_ts,
        "instructions": get_tunnel_instructions(),
    }


@app.post("/evals/run")
async def run_eval_suite(
    req: EvalRunRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Run verifiable harness conformance and control-plane evaluation suites against the live daemon."""
    import tempfile
    import time
    from towiu.eval_benchmarks import (
        run_blast_radius_eval,
        run_repro_and_ast_eval,
        run_worktree_isolation_eval,
    )

    started = time.perf_counter()
    suite = req.suite
    with tempfile.TemporaryDirectory(prefix="towiu_eval_") as tmp:
        ws = Path(tmp)
        if suite == "control-plane":
            raw = run_blast_radius_eval(ws)
            failures = raw.get("failures", [])
            total_cases = int(raw.get("cases_tested", 0))
            correct_cases = int(raw.get("correct", 0))
            rows = [
                {
                    "id": "cp-summary",
                    "name": f"Control Plane Blast Radius Classification ({correct_cases}/{total_cases} cases)",
                    "status": "PASS" if not failures else "FAIL",
                    "duration": f"{(time.perf_counter() - started):.2f}s",
                    "detail": f"Accuracy={round(raw.get('accuracy', 0) * 100, 1)}% · {len(failures)} misclassification(s)",
                }
            ]
            for i, fail in enumerate(failures):
                rows.append({
                    "id": f"cp-fail-{i+1}",
                    "name": f"Misclassified: {fail.get('fn')}",
                    "status": "FAIL",
                    "duration": f"{(time.perf_counter() - started):.2f}s",
                    "detail": f"Level={fail.get('level')} · expected={fail.get('expected_approval')} · actual={fail.get('actual_approval')}",
                })
        elif suite == "repro-ast":
            raw = await run_repro_and_ast_eval(ws)
            passed = raw.get("status") == "PASSED"
            rows = [
                {
                    "id": "ast-01",
                    "name": "Baseline Failing Reproduction Verification",
                    "status": "PASS" if raw.get("baseline_reproduced") else "FAIL",
                    "duration": f"{(time.perf_counter() - started):.2f}s",
                    "detail": "ReproductionEngine confirmed bug fails prior to patch",
                },
                {
                    "id": "ast-02",
                    "name": "ASTCodeEditor Fuzzy Patch + Syntax Guard",
                    "status": "PASS" if raw.get("patch_applied") else "FAIL",
                    "duration": f"{(time.perf_counter() - started):.2f}s",
                    "detail": "Patched target block cleanly and validated Python AST",
                },
                {
                    "id": "ast-03",
                    "name": "Post-Patch Reproduction Resolution Gate",
                    "status": "PASS" if passed else "FAIL",
                    "duration": f"{(time.perf_counter() - started):.2f}s",
                    "detail": raw.get("status", "UNKNOWN"),
                },
            ]
        elif suite == "isolation":
            raw = run_worktree_isolation_eval(ws)
            passed = raw.get("status") == "PASSED"
            rows = [
                {
                    "id": "iso-01",
                    "name": "Concurrent Session Directory Isolation",
                    "status": "PASS" if passed else "FAIL",
                    "duration": f"{(time.perf_counter() - started):.2f}s",
                    "detail": f"Isolated sessions={raw.get('isolated_sessions', 0)} · zero cross-session file bleed",
                }
            ]
        else:
            raise HTTPException(status_code=400, detail=f"Unknown eval suite '{suite}'")

    elapsed = time.perf_counter() - started
    passed_count = sum(1 for r in rows if r["status"] == "PASS")
    pass_rate = round((passed_count / len(rows)) * 100, 1) if rows else 0.0
    persisted = False

    if auth.mode == "supabase" and auth.token and auth.user_id:
        from towiu.supabase_db import SupabaseStore
        store = SupabaseStore.from_config(config)
        if store is not None:
            persisted = await store.record_eval_run(
                user_jwt=auth.token,
                user_id=auth.user_id,
                suite=suite,
                total=len(rows),
                passed=passed_count,
                pass_rate=pass_rate,
                elapsed_seconds=round(elapsed, 3),
                results=rows,
            )

    return {
        "status": "ok",
        "suite": suite,
        "total": len(rows),
        "passed": passed_count,
        "pass_rate": pass_rate,
        "elapsed_seconds": round(elapsed, 3),
        "persisted": persisted,
        "results": rows,
    }


@app.get("/evals/history")
async def get_eval_history(
    limit: int = 15,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Returns persisted evaluation runs from Pacy Labs Supabase when configured."""
    if auth.mode == "supabase" and auth.token:
        from towiu.supabase_db import SupabaseStore
        store = SupabaseStore.from_config(config)
        if store is not None:
            runs = await store.list_eval_runs(auth.token, limit=limit)
            return {"status": "ok", "source": "supabase", "runs": runs}
    return {"status": "ok", "source": "local", "runs": []}


@app.get("/user/settings")
async def get_user_settings_endpoint(auth: AuthResult = Depends(require_rest_auth)):
    """Load non-secret operator preferences from Pacy Labs Supabase when authenticated."""
    if auth.mode == "supabase" and auth.token and auth.user_id:
        from towiu.supabase_db import SupabaseStore
        store = SupabaseStore.from_config(config)
        if store is not None:
            row = await store.get_user_settings(auth.token, auth.user_id)
            return {"status": "ok", "source": "supabase", "settings": row}
    return {"status": "ok", "source": "local", "settings": None}


@app.put("/user/settings")
async def put_user_settings_endpoint(
    req: UserSettingsRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Save non-secret operator preferences to Pacy Labs Supabase when authenticated."""
    if auth.mode == "supabase" and auth.token and auth.user_id:
        from towiu.supabase_db import SupabaseStore
        store = SupabaseStore.from_config(config)
        if store is not None:
            saved = await store.upsert_user_settings(
                user_jwt=auth.token,
                user_id=auth.user_id,
                default_policy=req.default_policy,
                preferred_model_name=req.preferred_model_name,
                preferred_base_url=req.preferred_base_url,
            )
            return {"status": "ok", "persisted": saved, "source": "supabase"}
    return {"status": "ok", "persisted": False, "source": "local"}


@app.post("/turn")
async def execute_turn(
    req: RunTurnRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Synchronous REST turn execution with optional BYOK override."""
    custom_client = None
    if req.custom_model:
        from towiu.client import LLMClient
        custom_client = LLMClient(req.custom_model)

    base_ws = _user_base_workspace(auth)
    session_id, log = open_session(base_ws, req.session_id)
    session_ws = get_session_workspace(session_id, base_root=base_ws)
    session_policy = build_policy(req.policy, req.require_approval)
    turn_engine = AgentEngine(
        config,
        policy=session_policy,
        memory_store=_memory_store(base_ws),
        workspace_root=session_ws,
    )

    convo = await turn_engine.run_turn(
        req.messages,
        max_iterations=req.max_iterations,
        custom_client=custom_client,
        session_log=log,
    )
    return {"session_id": session_id, "conversation": convo}


class MetaSolveRequest(BaseModel):
    task: str
    k: int = 3
    sequential_refine: bool = False
    refine_rounds: int = 2


@app.post("/meta-solve")
async def meta_solve(
    req: MetaSolveRequest,
    _: AuthResult = Depends(require_rest_auth),
):
    """Harness² Propose–Probe–Compose: k candidate harnesses actually execute
    the task; the winner is selected on verification + behavioral contrasts.
    sequential_refine=True carries the winner forward through refine rounds."""
    from towiu.meta_harness import RecursiveMetaHarness

    meta = RecursiveMetaHarness(
        config,
        k=max(1, min(req.k, 4)),
        max_concurrency=config.meta_probe_concurrency,
    )
    result = await meta.solve(
        req.task,
        sequential_refine=req.sequential_refine,
        refine_rounds=max(1, min(req.refine_rounds, 4)),
    )
    return result


@app.websocket("/ws")
async def websocket_agent_stream(
    websocket: WebSocket,
    token: str | None = None,
):
    """Bidirectional streaming WebSocket with auth (Supabase JWT or shared
    token), per-session workspace isolation, JSONL session logs, resume, and
    human-approval round-trips."""
    presented = websocket.query_params.get("token") or token
    auth = await authorize(config, presented)
    if not auth.authenticated:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason=f"Unauthorized: {auth.reason}")
        return

    await websocket.accept()

    session_id: Optional[str] = None
    log: Optional[SessionLog] = None
    current_task: Optional[asyncio.Task] = None
    cancel_event: asyncio.Event = asyncio.Event()
    approval_queue: asyncio.Queue = asyncio.Queue()
    steer_queue: asyncio.Queue[str] = asyncio.Queue()
    follow_up_queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()

    async def request_approval(request: Dict[str, Any]) -> Optional[bool]:
        """Send an approval request to the operator and await their decision.

        Returns None on timeout, which the caller treats as denial.
        """
        approval_event = {
            "type": "approval_request",
            "session_id": session_id,
            **request,
        }
        await websocket.send_json(approval_event)
        from towiu.notifications import dispatch_webhook
        asyncio.create_task(dispatch_webhook(config, approval_event))
        try:
            decision: Optional[Dict[str, Any]] = await asyncio.wait_for(
                approval_queue.get(), timeout=config.approval_timeout_seconds
            )
        except asyncio.TimeoutError:
            await websocket.send_json({
                "type": "approval_expired",
                "session_id": session_id,
                "call_id": request.get("call_id"),
            })
            return None
        return decision.get("approved") is True

    async def _session_worker(initial_data: Dict[str, Any]):
        nonlocal session_id, log, cancel_event
        task_data: Optional[Dict[str, Any]] = initial_data

        while task_data:
            messages = task_data.get("messages", [])
            max_iter = task_data.get("max_iterations", 20)
            policy_name = task_data.get("policy", config.default_policy)
            require_approval = task_data.get("require_approval", config.require_approval)
            resume = task_data.get("resume", False)

            base_ws = _user_base_workspace(auth)
            # Session identity: client may supply one to resume; otherwise
            # a fresh session is created. The log is the source of truth.
            session_id, log = open_session(base_ws, task_data.get("session_id") or session_id)
            if resume and log.exists():
                replayed = log.history()
                if replayed:
                    messages = replayed + [
                        m for m in messages if m.get("role") == "user"
                    ][-1:]
            await websocket.send_json({"type": "session_start", "session_id": session_id, "resumed": resume})

            # Check for client-supplied BYOK configuration
            custom_client = None
            byok_data = task_data.get("byok") or task_data.get("model_config")
            if byok_data:
                from towiu.client import LLMClient
                custom_client = LLMClient(ModelProviderConfig(**byok_data))

            session_policy = build_policy(policy_name, require_approval)

            from towiu.repro import ReproductionEngine
            repro_engine = ReproductionEngine(base_ws / ".sessions" / session_id)

            async def stream_event(event: Dict[str, Any]):
                event["session_id"] = session_id
                await websocket.send_json(event)
                if log:
                    log.append(event)
                if event.get("type") in config.webhook_events:
                    from towiu.notifications import dispatch_webhook
                    asyncio.create_task(dispatch_webhook(config, event))

            session_ws = get_session_workspace(session_id, base_root=base_ws)
            session_engine = AgentEngine(
                config,
                policy=session_policy,
                repro_engine=repro_engine,
                memory_store=_memory_store(base_ws),
                workspace_root=session_ws,
                browser_manager=get_browser_manager(session_id, auth=auth),
            )

            try:
                convo = await session_engine.run_turn(
                    messages=messages,
                    max_iterations=max_iter,
                    event_callback=stream_event,
                    custom_client=custom_client,
                    approval_handler=request_approval if require_approval else None,
                    session_log=log,
                    cancel_event=cancel_event,
                    steer_queue=steer_queue,
                )
            except asyncio.CancelledError:
                convo = []

            # Notify turn completion
            await websocket.send_json({"type": "turn_complete", "session_id": session_id, "conversation": convo})

            # Check follow-up queue
            if not follow_up_queue.empty():
                try:
                    next_task = follow_up_queue.get_nowait()
                    await websocket.send_json({
                        "type": "follow_up_started",
                        "session_id": session_id,
                        "remaining_queue": follow_up_queue.qsize(),
                    })
                    task_data = next_task
                    cancel_event = asyncio.Event()
                except asyncio.QueueEmpty:
                    task_data = None
            else:
                task_data = None

        complete_event = {"type": "complete", "session_id": session_id, "conversation": convo}
        await websocket.send_json(complete_event)
        from towiu.notifications import dispatch_webhook
        asyncio.create_task(dispatch_webhook(config, complete_event))

    try:
        while True:
            raw_msg = await websocket.receive_text()
            data = json.loads(raw_msg)

            action = data.get("action")
            if action == "ping":
                await websocket.send_json({"type": "pong", "session_id": session_id})
                continue

            if action == "switch_session":
                target_sid = data.get("session_id")
                if target_sid:
                    session_id, log = open_session(_user_base_workspace(auth), target_sid)
                    history_events = log.load()
                    await websocket.send_json({
                        "type": "session_switched",
                        "session_id": session_id,
                        "events": history_events,
                    })
                continue

            if action == "annotate":
                import uuid
                ann_event = {
                    "type": "annotation_added",
                    "session_id": session_id,
                    "id": str(data.get("id") or f"ann_{uuid.uuid4().hex[:8]}"),
                    "target_index": int(data.get("target_index", -1)),
                    "target_kind": str(data.get("target_kind", "assistant_message")),
                    "excerpt": str(data.get("excerpt", ""))[:600],
                    "note": str(data.get("note", ""))[:1000],
                }
                if log is not None:
                    log.append(ann_event)
                await websocket.send_json(ann_event)
                continue

            if action == "approval_response":
                approval_queue.put_nowait(data)
                continue

            if action == "steer":
                steer_content = data.get("content", "").strip()
                if steer_content:
                    steer_queue.put_nowait(steer_content)
                    await websocket.send_json({
                        "type": "steer_queued",
                        "session_id": session_id,
                        "content": steer_content,
                    })
                continue

            if action == "cancel":
                if cancel_event is not None:
                    cancel_event.set()
                if current_task is not None and not current_task.done():
                    current_task.cancel()
                continue

            if action == "chat":
                # Asynchronous Follow-Up Queue:
                # If an agent turn is actively executing, queue this task rather than blocking or failing.
                if current_task is not None and not current_task.done():
                    follow_up_queue.put_nowait(data)
                    prompt_preview = ""
                    for m in data.get("messages", []):
                        if m.get("role") == "user" and isinstance(m.get("content"), str):
                            prompt_preview = m["content"]
                    await websocket.send_json({
                        "type": "follow_up_queued",
                        "session_id": session_id,
                        "queue_length": follow_up_queue.qsize(),
                        "prompt": prompt_preview[:120],
                    })
                    continue

                cancel_event = asyncio.Event()
                current_task = asyncio.create_task(_session_worker(data))

    except WebSocketDisconnect:
        if current_task is not None and not current_task.done():
            current_task.cancel()
    except Exception as e:
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass
    finally:
        b_key = f"{auth.user_id}:{session_id}" if (config.multi_tenant_workspaces and auth.user_id and session_id) else session_id
        if b_key and b_key in _browser_sessions:
            mgr = _browser_sessions.pop(b_key, None)
            if mgr is not None:
                try:
                    await mgr.close()
                except Exception:
                    pass


# ------------------------- IDE file service --------------------------------

class FileWriteRequest(BaseModel):
    path: str
    content: str
    session_id: Optional[str] = None


async def _rest_authorized(
    token: Optional[str],
    x_pacy_token: Optional[str],
    authorization: Optional[str],
) -> AuthResult:
    """REST auth: Supabase JWT (Authorization: Bearer), shared token
    (X-Pacy-Token header or ?token=), or open in local-dev mode."""
    presented = authorization
    if presented and presented.lower().startswith("bearer "):
        presented = presented[7:].strip()
    presented = presented or x_pacy_token or token
    return await authorize(config, presented)


@app.get("/auth/mode")
async def auth_mode():
    """Tells the UI which login surface to render."""
    has_sb = bool(config.supabase_url and config.supabase_anon_key)
    if has_sb:
        mode = "supabase"
    elif config.secret_token:
        mode = "token"
    else:
        mode = "none"
    return {
        "mode": mode,
        "allowlist_enabled": bool(config.auth_allow_emails),
    }


@app.get("/files")
async def list_files(
    path: str = ".",
    session_id: Optional[str] = None,
    token: Optional[str] = None,
    x_pacy_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
):
    auth = await _rest_authorized(token, x_pacy_token, authorization)
    if not auth.authenticated:
        raise HTTPException(status_code=401, detail=auth.reason or "Unauthorized")
    files = WorkspaceFiles(get_session_workspace(session_id, base_root=_user_base_workspace(auth)))
    try:
        return {"entries": files.list_tree(path)}
    except (PermissionError, FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/file")
async def read_file(
    path: str,
    session_id: Optional[str] = None,
    token: Optional[str] = None,
    x_pacy_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
):
    auth = await _rest_authorized(token, x_pacy_token, authorization)
    if not auth.authenticated:
        raise HTTPException(status_code=401, detail=auth.reason or "Unauthorized")
    files = WorkspaceFiles(get_session_workspace(session_id, base_root=_user_base_workspace(auth)))
    try:
        return files.read(path)
    except (PermissionError, FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/file")
async def write_file(
    req: FileWriteRequest,
    token: Optional[str] = None,
    x_pacy_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
):
    auth = await _rest_authorized(token, x_pacy_token, authorization)
    if not auth.authenticated:
        raise HTTPException(status_code=401, detail=auth.reason or "Unauthorized")
    files = WorkspaceFiles(get_session_workspace(req.session_id, base_root=_user_base_workspace(auth)))
    try:
        return files.write(req.path, req.content)
    except (PermissionError, FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))


class FileCreateRequest(BaseModel):
    path: str
    kind: str = "file"
    content: str = ""
    session_id: Optional[str] = None


class FileRenameRequest(BaseModel):
    old_path: str
    new_path: str
    session_id: Optional[str] = None


class BrowserActionRequest(BaseModel):
    action: str  # navigate | click | type | scroll | screenshot
    url: Optional[str] = None
    selector: Optional[str] = None
    text: Optional[str] = None
    submit: bool = False
    direction: str = "down"
    pixels: int = 600
    full_page: bool = False
    session_id: Optional[str] = None


class SessionRevertRequest(BaseModel):
    turn_index: int
    session_id: Optional[str] = None


@app.get("/file/raw")
async def read_raw_file(
    path: str,
    session_id: Optional[str] = None,
    auth: AuthResult = Depends(require_rest_auth),
):
    files = WorkspaceFiles(get_session_workspace(session_id, base_root=_user_base_workspace(auth)))
    try:
        raw, mime, _size = files.read_raw(path)
        return Response(content=raw, media_type=mime)
    except (PermissionError, FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/file/diff")
async def get_single_file_diff(
    path: str,
    session_id: Optional[str] = None,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Return original (HEAD) and current working-copy contents for side-by-side Monaco DiffEditor."""
    root = get_session_workspace(session_id, base_root=_user_base_workspace(auth))
    files = WorkspaceFiles(root)
    try:
        current_data = files.read(path)
        modified = current_data["content"]
    except (PermissionError, FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))

    rel_norm = path.replace("\\", "/").lstrip("./")
    proc = await asyncio.create_subprocess_exec(
        "git", "show", f"HEAD:{rel_norm}",
        cwd=str(root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, _ = await proc.communicate()
    original = out.decode("utf-8", errors="replace") if proc.returncode == 0 else ""
    return {"path": rel_norm, "original": original, "modified": modified}


@app.post("/file/create")
async def create_file_or_dir(
    req: FileCreateRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    files = WorkspaceFiles(get_session_workspace(req.session_id, base_root=_user_base_workspace(auth)))
    try:
        return files.create_entry(req.path, kind=req.kind, content=req.content)
    except (PermissionError, FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/file/rename")
async def rename_file_or_dir(
    req: FileRenameRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    files = WorkspaceFiles(get_session_workspace(req.session_id, base_root=_user_base_workspace(auth)))
    try:
        return files.rename_entry(req.old_path, req.new_path)
    except (PermissionError, FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/file")
async def delete_file_or_dir(
    path: str,
    session_id: Optional[str] = None,
    auth: AuthResult = Depends(require_rest_auth),
):
    files = WorkspaceFiles(get_session_workspace(session_id, base_root=_user_base_workspace(auth)))
    try:
        return files.delete_entry(path)
    except (PermissionError, FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/files/search")
async def search_workspace_files(
    q: str = "",
    session_id: Optional[str] = None,
    auth: AuthResult = Depends(require_rest_auth),
):
    files = WorkspaceFiles(get_session_workspace(session_id, base_root=_user_base_workspace(auth)))
    return {"entries": files.search_files(q)}


@app.get("/files/grep")
async def grep_workspace_files(
    q: str = "",
    session_id: Optional[str] = None,
    auth: AuthResult = Depends(require_rest_auth),
):
    files = WorkspaceFiles(get_session_workspace(session_id, base_root=_user_base_workspace(auth)))
    return {"matches": files.grep_workspace(q)}


@app.get("/mcp/servers")
async def list_mcp_servers(
    session_id: Optional[str] = None,
    auth: AuthResult = Depends(require_rest_auth),
):
    from towiu.mcp_client import MCPClientManager
    mgr = MCPClientManager(get_session_workspace(session_id, base_root=_user_base_workspace(auth)))
    if mgr.configs:
        await mgr.discover_all()
    return {
        "servers": mgr.server_status,
        "tools": [t.model_dump() for t in mgr.tools.values()],
    }


@app.get("/browser/state")
async def get_browser_state(
    session_id: Optional[str] = None,
    auth: AuthResult = Depends(require_rest_auth),
):
    mgr = get_browser_manager(session_id, auth=auth)
    return mgr.last_state


@app.post("/browser/action")
async def run_browser_action(
    req: BrowserActionRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    mgr = get_browser_manager(req.session_id, auth=auth)
    try:
        act = req.action.lower()
        if act == "navigate":
            return await mgr.navigate(req.url or "")
        if act == "click":
            return await mgr.click(req.selector or "")
        if act == "type":
            return await mgr.type_text(req.selector or "", req.text or "", submit=req.submit)
        if act == "scroll":
            return await mgr.scroll(direction=req.direction, pixels=req.pixels)
        if act == "screenshot":
            return await mgr.screenshot(full_page=req.full_page)
        raise HTTPException(status_code=400, detail=f"Unsupported browser action '{req.action}'")
    except (PermissionError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/session/revert")
async def revert_session_workspace(
    req: SessionRevertRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    from towiu.checkpoints import TurnCheckpointStore
    ws = get_session_workspace(req.session_id, base_root=_user_base_workspace(auth))
    store = TurnCheckpointStore(ws)
    ok = store.restore_turn(req.turn_index)
    if not ok:
        raise HTTPException(status_code=404, detail=f"No workspace checkpoint recorded for turn {req.turn_index}")
    return {"status": "reverted", "turn_index": req.turn_index}


@app.websocket("/ws/terminal")
async def websocket_terminal(websocket: WebSocket, token: str | None = None):
    """Persistent PTY shell bound to this connection, rooted at the workspace.

    Protocol (JSON): client -> {"type": "input", "data": "..."} | {"type": "resize", "cols": n, "rows": n} | {"type": "eof"};
    server -> {"type": "output", "data": "..."} | {"type": "exit", "code": n}.
    Uses ConPTY (`pywinpty`) on Windows and `pty.openpty()` on Unix with resize support.
    """
    presented = websocket.query_params.get("token") or token
    session_id = websocket.query_params.get("session_id")
    auth = await authorize(config, presented)
    if not auth.authenticated:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason=f"Unauthorized: {auth.reason}")
        return

    await websocket.accept()
    from towiu.pty_shell import PTYShellSession

    term_root = get_session_workspace(session_id, base_root=_user_base_workspace(auth))
    shell = PTYShellSession(term_root)
    await shell.start()

    async def pump_output():
        try:
            while True:
                chunk = await shell.read(4096)
                if not chunk:
                    break
                await websocket.send_json({"type": "output", "data": chunk})
            code = await shell.returncode()
            await websocket.send_json({"type": "exit", "code": code})
        except Exception:
            pass

    pump_task = asyncio.create_task(pump_output())
    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            mtype = msg.get("type")
            if mtype == "input":
                await shell.write(msg.get("data", ""))
            elif mtype == "resize":
                await shell.resize(msg.get("cols", 120), msg.get("rows", 32))
            elif mtype == "eof":
                await shell.send_eof()
    except WebSocketDisconnect:
        pass
    finally:
        pump_task.cancel()
        await shell.close()


@app.websocket("/ws/meta")
async def websocket_meta_stream(websocket: WebSocket, token: str | None = None):
    """Streaming Harness² session.

    Client sends: {"task": "...", "k": 3, "sequential_refine": false}
    Server streams: {"type": "meta_harness", "stage": "propose"|"refine"|"probe"|"compose", ...}
    then:            {"type": "complete", "result": {...}}
    """
    presented = websocket.query_params.get("token") or token
    auth = await authorize(config, presented)
    if not auth.authenticated:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason=f"Unauthorized: {auth.reason}")
        return

    await websocket.accept()
    from towiu.meta_harness import RecursiveMetaHarness

    try:
        raw = await websocket.receive_text()
        data = json.loads(raw)
        task = data.get("task", "")
        if not task.strip():
            await websocket.send_json({"type": "error", "message": "task is required"})
            return

        meta = RecursiveMetaHarness(
            config,
            k=max(1, min(int(data.get("k", 3)), 4)),
            max_concurrency=config.meta_probe_concurrency,
        )

        async def stream(event: Dict[str, Any]):
            await websocket.send_json(event)

        result = await meta.solve(
            task,
            event_callback=stream,
            sequential_refine=bool(data.get("sequential_refine", False)),
            refine_rounds=max(1, min(int(data.get("refine_rounds", 2)), 4)),
        )
        await websocket.send_json({"type": "complete", "result": result})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass


# ------------------------- Git Review & PR Endpoints (Human-in-the-Loop) ------------------

class CreatePRRequest(BaseModel):
    title: Optional[str] = None
    body: Optional[str] = None
    branch: Optional[str] = None
    session_id: Optional[str] = None


@app.get("/git/diff")
async def get_workspace_diff(
    session_id: Optional[str] = None,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Returns workspace git diff, status, and branch for human-in-the-loop review."""
    root = get_session_workspace(session_id, base_root=_user_base_workspace(auth))
    try:
        diff_proc = await asyncio.create_subprocess_exec(
            "git", "diff", "HEAD",
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        diff_out, _ = await diff_proc.communicate()
        diff_text = diff_out.decode("utf-8", errors="replace")

        # Fall back to uncommitted diff if no HEAD diff
        if not diff_text.strip():
            diff_proc2 = await asyncio.create_subprocess_exec(
                "git", "diff",
                cwd=str(root),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            d2_out, _ = await diff_proc2.communicate()
            diff_text = d2_out.decode("utf-8", errors="replace")

        stat_proc = await asyncio.create_subprocess_exec(
            "git", "status", "--porcelain",
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stat_out, _ = await stat_proc.communicate()
        stat_text = stat_out.decode("utf-8", errors="replace")

        branch_proc = await asyncio.create_subprocess_exec(
            "git", "branch", "--show-current",
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        branch_out, _ = await branch_proc.communicate()
        branch_text = branch_out.decode("utf-8", errors="replace").strip() or "master"

        files = []
        for line in stat_text.splitlines():
            line_s = line.strip()
            if len(line_s) >= 3:
                status_code = line[:2].strip()
                path = line[3:].strip()
                files.append({"path": path, "status": status_code})

        return {
            "status": "ok",
            "diff": diff_text,
            "files": files,
            "branch": branch_text,
            "total_files": len(files),
        }
    except Exception as e:
        return {"status": "error", "message": str(e), "diff": "", "files": [], "branch": "unknown"}


@app.post("/git/create-pr")
async def create_pull_request(
    req: CreatePRRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Creates a GitHub PR via gh CLI or prepares a formatted pull request draft."""
    root = get_session_workspace(req.session_id, base_root=_user_base_workspace(auth))
    title = req.title or "TOWIU: Autonomous update"
    body = req.body or (
        "### Summary of Changes\n"
        "Autonomous code update synthesized and verified by TOWIU engineering harness.\n\n"
        "- Grounded with stateful EvidenceGraph.\n"
        "- Passed all local reproduction test gates.\n"
    )
    target_branch = req.branch or "master"
    try:
        branch_proc = await asyncio.create_subprocess_exec(
            "git", "branch", "--show-current",
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        b_out, _ = await branch_proc.communicate()
        current_branch = b_out.decode("utf-8", errors="replace").strip() or "master"
        target_branch = req.branch or current_branch
        title = req.title or f"TOWIU: Autonomous update on {target_branch}"

        # Attempt to run gh pr create
        gh_proc = await asyncio.create_subprocess_exec(
            "gh", "pr", "create", "--title", title, "--body", body,
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        gh_out, gh_err = await gh_proc.communicate()
        if gh_proc.returncode == 0:
            pr_url = gh_out.decode("utf-8", errors="replace").strip()
            return {"status": "created", "url": pr_url, "title": title}
    except Exception:
        pass

    return {
        "status": "draft",
        "title": title,
        "body": body,
        "branch": target_branch,
        "message": "PR draft prepared. Run `gh pr create` or push to remote origin.",
    }


class DiscardFileRequest(BaseModel):
    path: str
    session_id: Optional[str] = None


@app.post("/git/discard-file")
async def discard_file_endpoint(
    req: DiscardFileRequest,
    auth: AuthResult = Depends(require_rest_auth),
):
    """Plandex-style selective change rejection: discards uncommitted changes for a specific file."""
    root = get_session_workspace(req.session_id, base_root=_user_base_workspace(auth)).resolve()
    file_path = req.path.strip()
    if not file_path:
        raise HTTPException(status_code=400, detail="File path is required")
    try:
        target = resolve_in_workspace(root, file_path)
        rel_path = str(target.relative_to(root)).replace("\\", "/")
    except PermissionError as e:
        raise HTTPException(status_code=400, detail=str(e))

    try:
        # First try git checkout (for tracked modified files)
        proc = await asyncio.create_subprocess_exec(
            "git", "checkout", "HEAD", "--", rel_path,
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        if proc.returncode == 0:
            return {"status": "discarded", "path": rel_path}

        # If untracked file, remove it safely within workspace
        if target.exists() and target.is_file():
            target.unlink()
            return {"status": "discarded", "path": rel_path}
    except Exception as e:
        return {"status": "error", "message": str(e), "path": rel_path}

    return {"status": "error", "message": "Failed to discard file", "path": rel_path}


def start():
    """CLI Entrypoint for the daemon."""
    import uvicorn
    uvicorn.run("towiu.server:app", host=config.host, port=config.port, reload=False)
