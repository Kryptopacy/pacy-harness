"""Best-candidate workspace checkpoints (Scaling Discovery Requires Forgetting).

The Forgetting paper's key mechanism: when a long agent run stalls, restart
from the BEST workspace state found so far — not the current (possibly
degraded) one. These checkpoints are cheap copies of the workspace using the
same ignore rules as probe snapshots, capped by file count so a large repo
never stalls the reset path.

`.pacy_repro` is deliberately excluded from both capture and restore:
the live reproduction scripts are the verification arbiter and must not be
rewound (or self-graded) by the agent being checked.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
from pathlib import Path
from typing import List, Optional

# Directories never captured or deleted during a restore.
WORKSPACE_IGNORE_PATTERNS = [
    ".git", "node_modules", ".venv", "__pycache__", ".next",
    ".sessions", ".towiu_meta", ".pytest_cache", ".pacy_repro",
]

# Above this many files, capture is skipped (restores fall back to the
# pre-reset state — same honesty contract as probe snapshots).
CHECKPOINT_MAX_FILES = 2000


def workspace_ignored(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pat) for pat in WORKSPACE_IGNORE_PATTERNS)


class WorkspaceCheckpoint:
    """Capture/restore of workspace file state for epochal resets.

    Only the single best state is retained (bounded disk). Scores are opaque
    floats — higher wins; ties keep the earlier (established) state so a
    plateauing run cannot churn its own best away.
    """

    def __init__(self, workspace_root: Path, store_dir: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.store_dir = store_dir or (
            self.workspace_root / ".towiu_meta" / "checkpoints"
        )
        self.best_path: Optional[Path] = None
        self.best_score: float = float("-inf")
        self.captures: int = 0

    def _snapshotable(self) -> bool:
        try:
            count = 0
            for _, dirnames, filenames in os.walk(self.workspace_root):
                dirnames[:] = [d for d in dirnames if not workspace_ignored(d)]
                for fn in filenames:
                    if not workspace_ignored(fn):
                        count += 1
                        if count > CHECKPOINT_MAX_FILES:
                            return False
            return True
        except OSError:
            return False

    def maybe_capture(self, score: float) -> bool:
        """Atomically copy the workspace iff it beats the current best score."""
        if score <= self.best_score or not self._snapshotable():
            return False
        dest = self.store_dir / "best"
        staging = self.store_dir / "best.tmp"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        for dirpath, dirnames, filenames in os.walk(self.workspace_root):
            dirnames[:] = [d for d in dirnames if not workspace_ignored(d)]
            rel_dir = os.path.relpath(dirpath, self.workspace_root)
            for fn in filenames:
                if workspace_ignored(fn):
                    continue
                rel = fn if rel_dir == "." else str(Path(rel_dir) / fn)
                target = staging / rel
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(Path(dirpath) / fn, target, follow_symlinks=False)
                except OSError:
                    continue
        shutil.rmtree(dest, ignore_errors=True)
        staging.rename(dest)
        self.best_path = dest
        self.best_score = score
        self.captures += 1
        return True

    def restore_best(self) -> bool:
        """Replace workspace contents with the best checkpoint.

        Ignored directories (.git, .pacy_repro, .towiu_meta, ...) are left
        untouched. Returns False when no checkpoint exists — the caller then
        keeps the current state.
        """
        if not self.best_path or not self.best_path.is_dir():
            return False
        # Remove current non-ignored files (checkpoint will replace them).
        for dirpath, dirnames, filenames in os.walk(self.workspace_root):
            dirnames[:] = [d for d in dirnames if not workspace_ignored(d)]
            for fn in filenames:
                if workspace_ignored(fn):
                    continue
                try:
                    (Path(dirpath) / fn).unlink(missing_ok=True)
                except OSError:
                    pass
        # Copy the best state back.
        for dirpath, dirnames, filenames in os.walk(self.best_path):
            dirnames[:] = [d for d in dirnames if not workspace_ignored(d)]
            rel_dir = os.path.relpath(dirpath, self.best_path)
            for fn in filenames:
                rel = fn if rel_dir == "." else str(Path(rel_dir) / fn)
                target = self.workspace_root / rel
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(Path(dirpath) / fn, target, follow_symlinks=False)
                except OSError:
                    continue
        return True


class TurnCheckpointStore:
    """Lightweight per-turn workspace snapshots for operator time-travel revert."""

    def __init__(self, workspace_root: Path, store_dir: Optional[Path] = None, max_turns: int = 20):
        self.workspace_root = Path(workspace_root).resolve()
        self.store_dir = store_dir or (self.workspace_root / ".towiu_meta" / "turn_checkpoints")
        self.max_turns = max_turns

    def capture_turn(self, turn_index: int) -> bool:
        cp = WorkspaceCheckpoint(self.workspace_root, store_dir=self.store_dir / f"turn_{turn_index}")
        return cp.maybe_capture(1.0)

    def restore_turn(self, turn_index: int) -> bool:
        cp = WorkspaceCheckpoint(self.workspace_root, store_dir=self.store_dir / f"turn_{turn_index}")
        best_dir = cp.store_dir / "best"
        if not best_dir.is_dir():
            return False
        cp.best_path = best_dir
        return cp.restore_best()

    def list_turns(self) -> List[int]:
        if not self.store_dir.is_dir():
            return []
        turns: List[int] = []
        for entry in self.store_dir.iterdir():
            if entry.is_dir() and entry.name.startswith("turn_") and (entry / "best").is_dir():
                try:
                    turns.append(int(entry.name.split("_", 1)[1]))
                except ValueError:
                    continue
        return sorted(turns)
