"""Automated Reproduction Testbed & Verification Loop for SWE-bench & Issue Solving."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Dict, List, Optional
from pydantic import BaseModel


class ReproductionStatus(BaseModel):
    has_repro_script: bool
    repro_file: Optional[str] = None
    baseline_failed: bool  # True means bug reproduced (exit code != 0)
    current_passed: bool   # True means bug fixed (exit code == 0)
    output: str


class ReproductionEngine:
    """Manages the lifecycle of writing a failing test first, patching code, and validating resolution."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = workspace_root.resolve()
        self.repro_dir = self.workspace_root / ".pacy_repro"
        self.repro_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_repro_path(self, filename: str) -> Path:
        """Confine reproduction script paths strictly inside .pacy_repro."""
        if not filename or not filename.strip():
            raise ValueError("Reproduction script filename cannot be empty")
        repro_root = self.repro_dir.resolve()
        candidate = (repro_root / filename).resolve()
        try:
            candidate.relative_to(repro_root)
        except ValueError:
            raise PermissionError(f"Reproduction path '{filename}' escapes .pacy_repro directory")
        return candidate

    async def register_repro_script(self, filename: str, script_content: str) -> Path:
        """Saves a standalone reproduction test script inside the workspace."""
        target = self._resolve_repro_path(filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        header = f"import sys\nfrom pathlib import Path\nsys.path.insert(0, {repr(str(self.workspace_root))})\n\n"
        target.write_text(header + script_content, encoding="utf-8")
        return target

    async def execute_repro_script(self, filename: str, timeout_seconds: int = 60) -> ReproductionStatus:
        """Executes the reproduction script and assesses failure/success."""
        try:
            target = self._resolve_repro_path(filename)
        except (PermissionError, ValueError) as e:
            return ReproductionStatus(
                has_repro_script=False,
                baseline_failed=False,
                current_passed=False,
                output=f"Invalid reproduction script path: {e}",
            )
        if not target.exists():
            return ReproductionStatus(
                has_repro_script=False,
                baseline_failed=False,
                current_passed=False,
                output=f"Reproduction script {filename} not found",
            )

        import os
        import sys
        from towiu.process import HardenedProcessRunner

        env = dict(os.environ)
        existing_py = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{self.workspace_root}{os.pathsep}{existing_py}" if existing_py else str(self.workspace_root)
        )

        exit_code, out, err = await HardenedProcessRunner.run_argv(
            [sys.executable, "-B", str(target)],
            cwd=self.workspace_root,
            timeout_seconds=timeout_seconds,
            env=env,
        )
        if exit_code == -1 and "timed out" in err.lower():
            return ReproductionStatus(
                has_repro_script=True,
                repro_file=str(target),
                baseline_failed=True,
                current_passed=False,
                output="Reproduction test execution timed out",
            )

        combined = (out + "\n" + err).strip()
        return ReproductionStatus(
            has_repro_script=True,
            repro_file=str(target),
            baseline_failed=(exit_code != 0),
            current_passed=(exit_code == 0),
            output=f"[Exit Code {exit_code}]\n{combined}",
        )
