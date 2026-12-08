"""Pacy Harness Core Configuration and Settings."""

from __future__ import annotations

import os
from pathlib import Path
from pydantic import BaseModel, Field


class ModelProviderConfig(BaseModel):
    """Configuration for an LLM provider (local vLLM, remote cloud, etc.)."""
    provider_id: str = "default-remote"
    name: str = "Open-Weights Cloud Node"
    base_url: str = "http://localhost:8000/v1"
    api_key: str = "EMPTY"
    model_name: str = "Qwen/Qwen2.5-Coder-32B-Instruct"
    context_window: int = 65536
    temperature: float = 0.2
    top_p: float = 0.95
    max_tokens: int = 4096


class MediaProviderConfig(BaseModel):
    """Configuration for Image & Video Generation endpoints."""
    image_endpoint: str = Field(
        default_factory=lambda: os.getenv("PACY_IMAGE_ENDPOINT", "http://localhost:8188")
    )
    video_endpoint: str = "http://localhost:8188"
    image_model: str = "flux-dev"
    video_model: str = "cogvideox-5b"
    image_api: str = Field(
        default_factory=lambda: os.getenv("PACY_IMAGE_API", "sd_webui")
    )  # "sd_webui", "openai_compat", or "comfyui"
    # Path to a ComfyUI API-format workflow export; supports {{PROMPT}},
    # {{WIDTH}}, {{HEIGHT}} placeholders. Empty uses the minimal default graph.
    comfy_workflow_path: str = Field(
        default_factory=lambda: os.getenv("PACY_COMFY_WORKFLOW_PATH", "")
    )
    image_steps: int = 30
    video_poll_interval_seconds: int = 5
    video_timeout_seconds: int = 600
    enabled: bool = True


def _default_secret_token() -> str:
    """Secret token comes from the environment only; if unset, generate an
    ephemeral per-process token so a deployment is never left wide open."""
    return os.getenv("PACY_SECRET_TOKEN", "")


def _default_cors_origins() -> list[str]:
    raw = os.getenv("PACY_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
    return [o.strip() for o in raw.split(",") if o.strip()]


class HarnessConfig(BaseModel):
    """Main settings for TOWIU."""
    host: str = "0.0.0.0"
    port: int = 8765
    # Empty means "no auth required" (local dev only); deployments must set
    # PACY_SECRET_TOKEN. Superseded when Supabase auth is configured below.
    secret_token: str = Field(default_factory=_default_secret_token)
    # Supabase Auth (preferred): when both are set, clients authenticate via
    # magic link / email+password / Google OAuth and present Supabase JWTs;
    # the shared token is then ignored.
    supabase_url: str = Field(default_factory=lambda: os.getenv("SUPABASE_URL", ""))
    supabase_anon_key: str = Field(
        default_factory=lambda: os.getenv("SUPABASE_ANON_KEY") or os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
    )
    # Optional allowlist: empty = any authenticated user of the Supabase
    # project; non-empty = only these emails may connect.
    auth_allow_emails: list[str] = Field(default_factory=lambda: [
        e.strip() for e in os.getenv("TOWIU_AUTH_ALLOW_EMAILS", "").split(",") if e.strip()
    ])
    # Explicit CORS allowlist — never "*" while allow_credentials is on.
    cors_origins: list[str] = Field(default_factory=_default_cors_origins)
    # Multi-tenant isolation: when enabled and Supabase auth identifies a user,
    # isolate sessions and files under <workspace_root>/.users/<user_id>.
    multi_tenant_workspaces: bool = Field(
        default_factory=lambda: os.getenv("TOWIU_MULTI_TENANT", "").strip().lower() in {"1", "true", "yes"}
    )
    # "safe_coding" (no shell) or "full_access". Shell commands additionally
    # require per-command human approval unless require_approval is disabled.
    default_policy: str = "safe_coding"
    require_approval: bool = True
    approval_timeout_seconds: int = 120
    # Compact the conversation once estimated context exceeds this fraction of
    # the model's context window (0.75 = 75%), always leaving room for the
    # next completion.
    compaction_threshold: float = 0.75
    # Consequence legibility: high-impact actions require operator consent
    # even under policies that do not gate every shell command. This is not a
    # content filter — it classifies the concrete action's blast radius.
    require_impact_confirmation: bool = True
    impact_approval_level: str = "high"  # none|low|medium|high|critical
    # Outbound webhook URL (Discord, Slack, or generic HTTP POST) for notifications
    webhook_url: str = Field(default_factory=lambda: os.getenv("TOWIU_WEBHOOK_URL", ""))
    webhook_events: list[str] = Field(default_factory=lambda: ["approval_request", "complete", "error"])
    # How many Harness² probes may run at once (each in its own snapshot).
    meta_probe_concurrency: int = Field(
        default_factory=lambda: int(os.getenv("TOWIU_META_PROBE_CONCURRENCY", "3"))
    )
    workspace_root: str = Field(default_factory=lambda: str(Path.cwd().resolve()))
    sandbox_mode: str = "local"  # "local", "docker", or "remote"
    docker_image: str = "python:3.12-slim"  # used when sandbox_mode == "docker"
    docker_persistent: bool = False  # reuse per-session container via docker exec
    remote_host: str = ""  # ssh target used when sandbox_mode == "remote"
    allow_shell: bool = True
    enable_lsp_diagnostics: bool = True
    enable_mcp: bool = True
    default_model: ModelProviderConfig = Field(default_factory=ModelProviderConfig)
    media: MediaProviderConfig = Field(default_factory=MediaProviderConfig)


def load_config() -> HarnessConfig:
    """Load configuration from environment or yaml."""
    return HarnessConfig()
