"""Real Docker-based SWE-bench Verified Testbed Evaluation Harness.

Lifecycle per instance:
1. Prompt the agent with the issue; the agent patches the workspace.
2. Extract a unified git diff from the workspace.
3. Launch the SWE-bench eval container, apply the model patch, apply the
   test patch, and run the FAIL_TO_PASS (and PASS_TO_PASS) test specs.
4. resolved = every FAIL_TO_PASS test passes and no PASS_TO_PASS regression.

Requires Docker; when the daemon is unavailable the summary reports the
infrastructure failure instead of pretending the instance was resolved.
"""

from __future__ import annotations

import asyncio
import json
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel
from towiu.agent import AgentEngine
from towiu.config import HarnessConfig
from towiu.process import HardenedProcessRunner


class SWEBenchInstance(BaseModel):
    instance_id: str
    repo: str
    base_commit: str
    problem_statement: str
    test_patch: Optional[str] = None
    fail_to_pass: List[str] = []   # pytest node ids that must flip to passing
    pass_to_pass: List[str] = []   # pytest node ids that must keep passing
    version: Optional[str] = None


class SWEBenchEvalSummary(BaseModel):
    instance_id: str
    resolved: bool
    patch_length: int
    test_output: str
    patch_diff: str
    infrastructure_error: bool = False


class SWEBenchDockerHarness:
    """Executes SWE-bench instances inside actual Docker container environments."""

    def __init__(self, config: HarnessConfig, docker_image_prefix: str = "swebench/sweb.eval"):
        self.config = config
        self.docker_image_prefix = docker_image_prefix

    async def run_instance(self, instance: SWEBenchInstance, agent: AgentEngine) -> SWEBenchEvalSummary:
        prompt = f"""You are tasked with solving real SWE-bench Verified issue `{instance.instance_id}` on `{instance.repo}`.

PROBLEM DESCRIPTION:
{instance.problem_statement}

REQUIRED PROCEDURE:
1. Locate the bug using file inspection and search.
2. Formulate a reproduction test script that currently fails.
3. Apply targeted, minimal fixes using diff or block patching.
4. Verify that the reproduction test passes without regression.
"""
        messages = [{"role": "user", "content": prompt}]
        await agent.run_turn(messages, max_iterations=25)

        patch = await self._extract_git_diff()
        if not patch.strip():
            return SWEBenchEvalSummary(
                instance_id=instance.instance_id,
                resolved=False,
                patch_length=0,
                test_output="Agent produced no patch (empty git diff).",
                patch_diff="",
            )

        if instance.test_patch and instance.fail_to_pass:
            return await self._verify_in_container(instance, patch)
        # Without test specs we can only report that a patch exists — never
        # claim it was resolved.
        return SWEBenchEvalSummary(
            instance_id=instance.instance_id,
            resolved=False,
            patch_length=len(patch),
            test_output="No FAIL_TO_PASS/test_patch specs supplied; patch extracted but unverified.",
            patch_diff=patch,
        )

    async def _extract_git_diff(self) -> str:
        ws = Path(self.config.workspace_root)
        # Include newly created untracked files without altering tracked commits.
        await HardenedProcessRunner.run_argv(
            ["git", "add", "-N", "."],
            ws,
            timeout_seconds=15,
        )
        ret, out, _ = await HardenedProcessRunner.run_argv(
            ["git", "diff", "HEAD"],
            ws,
            timeout_seconds=30,
        )
        if ret != 0 or not out.strip():
            _, out, _ = await HardenedProcessRunner.run_argv(
                ["git", "diff"],
                ws,
                timeout_seconds=30,
            )
        return out

    def _image_for(self, instance: SWEBenchInstance) -> str:
        version = instance.version or "latest"
        return f"{self.docker_image_prefix}.{instance.repo.replace('/', '_')}:{version}"

    @staticmethod
    def _is_docker_infra_error(ret: int, err: str) -> bool:
        lower = err.lower()
        return (
            ret == 127
            or "command not found" in lower
            or "cannot connect to the docker daemon" in lower
            or "is the docker daemon running" in lower
            or "unable to find image" in lower
        )

    async def _verify_in_container(self, instance: SWEBenchInstance, patch: str) -> SWEBenchEvalSummary:
        import shutil
        import tempfile

        image = self._image_for(instance)
        workspace = Path(self.config.workspace_root).resolve()

        with tempfile.TemporaryDirectory(prefix=f"towiu_swe_{instance.instance_id}_") as tmp_dir:
            stage = Path(tmp_dir)
            # Copy workspace into temp staging directory so container git checkout/apply
            # never mutates or corrupts the host workspace.
            shutil.copytree(
                workspace,
                stage / "repo",
                ignore=shutil.ignore_patterns(".venv", "node_modules", "__pycache__", ".towiu_meta", ".sessions"),
                dirs_exist_ok=True,
            )
            repo_dir = stage / "repo"
            (repo_dir / ".pacy_model.patch").write_text(patch, encoding="utf-8")
            if instance.test_patch:
                (repo_dir / ".pacy_test.patch").write_text(instance.test_patch, encoding="utf-8")

            async def docker_bash(script: str, timeout: int = 900) -> tuple[int, str, str]:
                argv = [
                    "docker", "run", "--rm",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "-v", f"{repo_dir}:/workspace",
                    "-w", "/workspace",
                    image,
                    "bash", "-lc", script,
                ]
                return await HardenedProcessRunner.run_argv(argv, repo_dir, timeout_seconds=timeout)

            apply_parts = [
                f"git checkout -q {shlex.quote(instance.base_commit)}",
                "git apply --whitespace=fix /workspace/.pacy_model.patch",
            ]
            if instance.test_patch:
                apply_parts.append("git apply --whitespace=fix /workspace/.pacy_test.patch")
            apply_ret, _, apply_err = await docker_bash(" && ".join(apply_parts))

            if apply_ret != 0:
                infra_err = self._is_docker_infra_error(apply_ret, apply_err)
                return SWEBenchEvalSummary(
                    instance_id=instance.instance_id,
                    resolved=False,
                    patch_length=len(patch),
                    test_output=(
                        f"Docker infrastructure error:\n{apply_err[-2000:]}"
                        if infra_err
                        else f"Patch failed to apply in container:\n{apply_err[-2000:]}"
                    ),
                    patch_diff=patch,
                    infrastructure_error=infra_err,
                )

            # Pass pytest targets as argv to python -m pytest inside the container
            # via docker run ... python -m pytest -q <targets...> (no nested bash single quotes).
            f2p_argv = [
                "docker", "run", "--rm",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "-v", f"{repo_dir}:/workspace",
                "-w", "/workspace",
                image,
                "python", "-m", "pytest", "-q", *instance.fail_to_pass,
            ]
            ret, out, err = await HardenedProcessRunner.run_argv(f2p_argv, repo_dir, timeout_seconds=1800)
            if self._is_docker_infra_error(ret, err):
                return SWEBenchEvalSummary(
                    instance_id=instance.instance_id,
                    resolved=False,
                    patch_length=len(patch),
                    test_output=f"Docker infrastructure error:\n{err[-2000:]}",
                    patch_diff=patch,
                    infrastructure_error=True,
                )

            test_output = out[-4000:] + ("\n" + err[-2000:] if err.strip() else "")
            resolved = ret == 0
            if resolved and instance.pass_to_pass:
                p2p_argv = [
                    "docker", "run", "--rm",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "-v", f"{repo_dir}:/workspace",
                    "-w", "/workspace",
                    image,
                    "python", "-m", "pytest", "-q", *instance.pass_to_pass,
                ]
                ret2, out2, err2 = await HardenedProcessRunner.run_argv(p2p_argv, repo_dir, timeout_seconds=1800)
                resolved = ret2 == 0
                if not resolved:
                    test_output += f"\n\n[PASS_TO_PASS REGRESSION]\n{out2[-2000:]}\n{err2[-1000:]}"

            return SWEBenchEvalSummary(
                instance_id=instance.instance_id,
                resolved=resolved,
                patch_length=len(patch),
                test_output=test_output or f"pytest exited {ret}",
                patch_diff=patch,
            )
