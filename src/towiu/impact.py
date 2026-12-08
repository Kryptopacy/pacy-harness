"""Consequence legibility — assess what a tool call will actually do.

This is deliberately *not* a content filter. It does not inspect prompts or
model output for words, and it never blocks anything by itself. It inspects
the concrete action the agent is about to take (the command string, the file
path) and reports its realistic blast radius so the operator can consent with
full information.

Levels:
  none     — no side effects (reads, listings)
  low      — routine workspace edits and builds
  medium   — network egress, dependency installs, publishes to remotes
  high     — destructive or credential-touching, but scoped/limited
  critical — irreversible or system-wide destruction, remote code execution

Categories surface *why*: destructive, network_egress, secret_access,
outside_workspace, privilege, remote_code, publish.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

LEVEL_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


class ImpactAssessment(BaseModel):
    level: str = "none"
    reasons: List[str] = Field(default_factory=list)
    categories: List[str] = Field(default_factory=list)

    def at_least(self, level: str) -> bool:
        return LEVEL_ORDER[self.level] >= LEVEL_ORDER[level]


def _bump(current: str, candidate: str) -> str:
    return candidate if LEVEL_ORDER[candidate] > LEVEL_ORDER[current] else current


# --- terminal command classification --------------------------------------

CRITICAL_PATTERNS = [
    (r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f?|-[a-zA-Z]*f[a-zA-Z]*r)\s+(/|~|\$HOME)\s*($|;|&|\|)", "recursive delete of a home or root path"),
    (r"\brm\s+-[a-zA-Z]*\s+--no-preserve-root", "recursive delete with --no-preserve-root"),
    (r"\bmkfs(\.\w+)?\b", "filesystem format"),
    (r"\bdd\s+[^\n]*\bof=/dev/", "raw device write (dd of=/dev/...)"),
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "fork bomb"),
    (r"\bformat\s+[a-zA-Z]:", "drive format"),
    (r"\bdiskpart\b", "raw disk partitioning"),
    (r"\bshutdown\b|\breboot\b|\bpoweroff\b", "host shutdown"),
    (r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(ba)?sh\b", "remote script piped straight into a shell"),
    (r"\bgit\s+push\b[^\n]*--force(?!-with-lease)", "force-push overwriting remote history"),
    (r"\b(drop|truncate)\s+(database|table)\b", "database destruction"),
    (r"\bchmod\s+-R\s+777\s+/\s", "world-writable root"),
]

HIGH_PATTERNS = [
    (r"\brm\s+-[a-zA-Z]*r", "recursive delete"),
    (r"\brm\s+-[a-zA-Z]*f[^\n]*\*", "forced wildcard file deletion"),
    (r"\b(remove-item|del)\b[^\n]*(-recurse|-r\b|/s\b)", "recursive delete"),
    (r"\bgit\s+reset\s+--hard\b", "discards uncommitted work"),
    (r"\bgit\s+clean\s+-[a-zA-Z]*[fdx]", "deletes untracked files"),
    (r"\bgit\s+checkout\s+--\s+\.", "discards uncommitted changes"),
    (r"\bsudo\b|\brunas\b|\bStart-Process\s+.*-Verb\s+RunAs", "privilege escalation"),
    (r"\bdocker\s+system\s+prune\b", "removes all unused docker data"),
    (r"\bdocker\s+run\b[^\n]*--privileged", "privileged container"),
    (r"\bkill\s+-9\b|\btaskkill\b[^\n]*/f\b|\bstop-process\b", "force-kills processes"),
    (r"\bpip\s+install\b[^\n]*--break-system-packages", "modifies system python packages"),
    (r"\b(npm|yarn|pnpm)\s+(publish|unpublish)\b", "publishes a package to a public registry"),
    (r"\b(aws|gcloud|az)\s+[a-z-]+\s+(delete|terminate|destroy)\b", "deletes cloud resources"),
    (r"\bdrop\s+(index|schema|view)\b", "database object destruction"),
]

MEDIUM_PATTERNS = [
    (r"\b(curl|wget|invoke-webrequest|iwr|scp|sftp|ssh|nc|netcat|telnet)\b", "network egress / remote access"),
    (r"\b(pip|npm|yarn|pnpm|apt|apt-get|brew|choco|winget|uv)\s+(install|add|remove|upgrade)\b", "installs or removes dependencies"),
    (r"\bgit\s+push\b", "uploads commits to a remote"),
    (r"\bgit\s+clone\b", "downloads code from a remote"),
    (r"\bdocker\s+(run|build|push|pull)\b", "builds or runs containers"),
    (r"\bpython\s+-c\b|\bnode\s+-e\b", "executes an inline script"),
    (r"\bmv\b[^\n]*\s(/|\w:\\)", "moves files to an absolute path"),
    (r">\s*(/|[a-zA-Z]:\\)", "redirects output to an absolute path"),
]

SECRET_PATTERNS = [
    r"id_rsa", r"id_ed25519", r"\.env($|\b)", r"\.pem$", r"\.p12$",
    r"\.aws[/\\]credentials", r"\.npmrc", r"\.netrc", r"\.docker[/\\]config\.json",
    r"credentials\.json", r"kubeconfig", r"\.git-credentials", r"secrets?\.(ya?ml|json|toml)",
]

ABSOLUTE_PATH_RE = re.compile(r"(?<![\w.-])(/(?:[\w.-]+/)*[\w.-]+|[a-zA-Z]:\\[^\s'\"]+)")


def _command_words(command: str) -> List[str]:
    try:
        return shlex.split(command, posix=False)
    except ValueError:
        return command.split()


def assess_terminal_command(command: str, workspace_root: Optional[Path] = None) -> ImpactAssessment:
    """Classify a shell command's blast radius."""
    assessment = ImpactAssessment()
    text = command or ""

    for pattern, reason in CRITICAL_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            assessment.level = _bump(assessment.level, "critical")
            assessment.reasons.append(reason)
            if "delete" in reason or "format" in reason or "destroy" in reason:
                _add_category(assessment, "destructive")
            if "remote script" in reason:
                _add_category(assessment, "remote_code")
            if "push" in reason:
                _add_category(assessment, "publish")

    for pattern, reason in HIGH_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            assessment.level = _bump(assessment.level, "high")
            assessment.reasons.append(reason)
            if "delete" in reason or "discard" in reason or "kill" in reason or "destruction" in reason:
                _add_category(assessment, "destructive")
            if "privilege" in reason or "system" in reason:
                _add_category(assessment, "privilege")
            if "publish" in reason:
                _add_category(assessment, "publish")

    for pattern, reason in MEDIUM_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            assessment.level = _bump(assessment.level, "medium")
            assessment.reasons.append(reason)
            if "network" in reason or "remote" in reason or "containers" in reason or "dependencies" in reason:
                _add_category(assessment, "network_egress")

    # Absolute paths outside the workspace: the sandbox confines file *tools*,
    # but a shell command can still reach them. URLs are stripped first so
    # "https://host/path" is not mistaken for a filesystem path.
    if workspace_root is not None:
        root = str(workspace_root.resolve()).replace("\\", "/").rstrip("/")
        path_scan = re.sub(r"[a-zA-Z][a-zA-Z0-9+.-]*://\S+", " ", text)
        for candidate in ABSOLUTE_PATH_RE.findall(path_scan):
            normalized = candidate.replace("\\", "/")
            if len(normalized) < 3:
                continue
            if not normalized.lower().startswith(root.lower()):
                assessment.level = _bump(assessment.level, "high")
                assessment.reasons.append(f"touches absolute path outside the workspace: {candidate}")
                _add_category(assessment, "outside_workspace")
                break

    if not assessment.reasons:
        assessment.level = "low" if text.strip() else "none"
        assessment.reasons.append("routine workspace command" if text.strip() else "empty command")

    return _dedupe(assessment)


def assess_file_path(path: str) -> ImpactAssessment:
    """Flag reads/writes that target credentials."""
    assessment = ImpactAssessment(level="low")
    lowered = (path or "").replace("\\", "/").lower()
    for pattern in SECRET_PATTERNS:
        if re.search(pattern, lowered):
            assessment.level = "high"
            assessment.reasons.append(f"targets a credential or secret file ({path})")
            _add_category(assessment, "secret_access")
            break
    else:
        assessment.reasons.append(f"workspace file: {path}")
    return _dedupe(assessment)


def assess_tool_call(
    tool_name: str, arguments: Dict[str, Any], workspace_root: Optional[Path] = None
) -> ImpactAssessment:
    """Assess one tool invocation. Always returns an assessment; never raises."""
    try:
        if tool_name == "run_terminal_command":
            return assess_terminal_command(str(arguments.get("command", "")), workspace_root)
        if tool_name == "read_file":
            return assess_file_path(str(arguments.get("path", "")))
        if tool_name in ("write_file", "patch_file_content", "apply_unified_diff"):
            base = assess_file_path(str(arguments.get("path", "")))
            base.reasons.insert(0, "modifies a workspace file")
            return _dedupe(base)
        if tool_name in ("generate_image", "generate_video"):
            return ImpactAssessment(
                level="medium",
                reasons=["sends the prompt to an external media endpoint"],
                categories=["network_egress"],
            )
        if tool_name == "update_scratchpad":
            return ImpactAssessment(level="low", reasons=["updates the task scratchpad"])
        return ImpactAssessment(level="none", reasons=[f"no side effects detected for '{tool_name}'"])
    except Exception:
        # A classifier bug must never block or crash a tool call.
        return ImpactAssessment(level="low", reasons=["impact assessment unavailable"])


def _add_category(assessment: ImpactAssessment, category: str) -> None:
    if category not in assessment.categories:
        assessment.categories.append(category)


def _dedupe(assessment: ImpactAssessment) -> ImpactAssessment:
    seen = set()
    unique = []
    for reason in assessment.reasons:
        if reason not in seen:
            seen.add(reason)
            unique.append(reason)
    assessment.reasons = unique
    return assessment
