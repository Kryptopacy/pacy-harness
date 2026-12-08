"""DeepSeek-style Fine-Grained Permissions & Execution Capability Scopes.

Inspired by DeepSeek Harness (dsh) plugin composability:
Users can toggle exact security and capability scopes per session:
- READ_ONLY: Inspect codebase only (read_file, list_directory).
- SAFE_CODE: Code & AST patch generation only (read_file, write_file, patch_file_content).
- FULL_EXECUTION: Complete terminal access, test running, sub-process execution.
- MEDIA_SYNTHESIS: Image & video generation pipeline calls.
- SUBAGENT_DELEGATION: Ability to spawn and manage child agents.
"""

from __future__ import annotations

from enum import Enum
from typing import List, Set
from pydantic import BaseModel, Field


class AccessScope(str, Enum):
    READ_FILES = "read_files"
    WRITE_FILES = "write_files"
    PATCH_FILES = "patch_files"
    EXECUTE_TERMINAL = "execute_terminal"
    SPAWN_SUBAGENTS = "spawn_subagents"
    GENERATE_MEDIA = "generate_media"
    BROWSER = "browser"
    WEB_ACCESS = "web_access"


class AccessPolicy(BaseModel):
    """Configures the exact capabilities granted to an agent session."""
    name: str = "Standard Engineering Policy"
    allowed_scopes: Set[AccessScope] = Field(default_factory=lambda: {
        AccessScope.READ_FILES,
        AccessScope.WRITE_FILES,
        AccessScope.PATCH_FILES,
        AccessScope.EXECUTE_TERMINAL,
        AccessScope.SPAWN_SUBAGENTS,
        AccessScope.GENERATE_MEDIA,
    })
    read_only_mode: bool = False
    require_human_confirmation_for_commands: bool = False

    def can_access(self, scope: AccessScope) -> bool:
        if self.read_only_mode and scope not in {AccessScope.READ_FILES}:
            return False
        return scope in self.allowed_scopes

    @classmethod
    def read_only(cls) -> AccessPolicy:
        return cls(
            name="Read-Only Audit Policy",
            allowed_scopes={AccessScope.READ_FILES},
            read_only_mode=True,
        )

    @classmethod
    def safe_coding(cls) -> AccessPolicy:
        return cls(
            name="Safe Coding Policy (No Shell)",
            allowed_scopes={
                AccessScope.READ_FILES,
                AccessScope.WRITE_FILES,
                AccessScope.PATCH_FILES,
            },
        )

    @classmethod
    def full_access(cls) -> AccessPolicy:
        return cls(
            name="Full Autonomous Access",
            allowed_scopes=set(AccessScope),
        )
