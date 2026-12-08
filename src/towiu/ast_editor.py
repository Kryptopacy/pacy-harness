"""AST and Unified Diff Patching Engine for 2026-grade code modifications."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Optional
from pydantic import BaseModel
import whatthepatch


def _validate_python_syntax(file_path: Path, original_text: str, new_text: str) -> Optional[str]:
    """If editing a syntactically valid .py file introduces a SyntaxError, return the error message."""
    if file_path.suffix != ".py":
        return None
    try:
        ast.parse(original_text)
    except SyntaxError:
        # Original file was already invalid (e.g. agent is fixing a syntax error).
        return None
    try:
        ast.parse(new_text)
        return None
    except SyntaxError as e:
        return f"Edit introduced Python SyntaxError at line {e.lineno}: {e.msg}"


class PatchResult(BaseModel):
    success: bool
    path: str
    original_lines: int
    modified_lines: int
    diff_stat: str
    error: Optional[str] = None


class ASTCodeEditor:
    """High-precision code patching engine supporting unified diffs, fuzzy indentation matching, and AST syntax guards."""

    @staticmethod
    def apply_unified_diff(file_path: Path, patch_text: str) -> PatchResult:
        """Applies a standard unified diff (hunk by hunk) to a file with syntax validation."""
        if not file_path.exists():
            return PatchResult(
                success=False,
                path=str(file_path),
                original_lines=0,
                modified_lines=0,
                diff_stat="",
                error=f"File {file_path} does not exist",
            )

        raw_text = file_path.read_text(encoding="utf-8", errors="replace")
        newline = "\r\n" if "\r\n" in raw_text else "\n"
        had_trailing_nl = raw_text.endswith("\n")
        content = raw_text.splitlines()

        try:
            diffs = list(whatthepatch.parse_patch(patch_text))
            if not diffs:
                return PatchResult(
                    success=False,
                    path=str(file_path),
                    original_lines=len(content),
                    modified_lines=len(content),
                    diff_stat="",
                    error="No valid unified diff hunks found in input",
                )

            diff = diffs[0]
            new_lines = whatthepatch.apply_diff(diff, content)

            if new_lines is None:
                return PatchResult(
                    success=False,
                    path=str(file_path),
                    original_lines=len(content),
                    modified_lines=len(content),
                    diff_stat="",
                    error="Unified diff hunk application failed due to context mismatch",
                )

            new_text = newline.join(new_lines) + (newline if had_trailing_nl and new_lines else "")
            syntax_err = _validate_python_syntax(file_path, raw_text, new_text)
            if syntax_err:
                return PatchResult(
                    success=False,
                    path=str(file_path),
                    original_lines=len(content),
                    modified_lines=len(content),
                    diff_stat="",
                    error=syntax_err,
                )

            file_path.write_text(new_text, encoding="utf-8", newline="")
            delta = len(new_lines) - len(content)
            return PatchResult(
                success=True,
                path=str(file_path),
                original_lines=len(content),
                modified_lines=len(new_lines),
                diff_stat=f"{delta:+d} lines",
            )
        except Exception as e:
            return PatchResult(
                success=False,
                path=str(file_path),
                original_lines=len(content),
                modified_lines=len(content),
                diff_stat="",
                error=f"Exception applying patch: {str(e)}",
            )

    @staticmethod
    def replace_block_fuzzy(file_path: Path, target_block: str, replacement_block: str) -> PatchResult:
        """Robust multi-line replacement that preserves line endings, tolerates indentation shifts, and validates syntax."""
        if not file_path.exists():
            return PatchResult(
                success=False,
                path=str(file_path),
                original_lines=0,
                modified_lines=0,
                diff_stat="",
                error=f"File {file_path} does not exist",
            )

        if not target_block or not target_block.strip():
            return PatchResult(
                success=False,
                path=str(file_path),
                original_lines=0,
                modified_lines=0,
                diff_stat="",
                error="Target code block cannot be empty",
            )

        text = file_path.read_text(encoding="utf-8", errors="replace")
        newline = "\r\n" if "\r\n" in text else "\n"
        had_trailing_nl = text.endswith("\n")
        target_norm = target_block.replace("\r\n", "\n")
        repl_norm = replacement_block.replace("\r\n", "\n")
        text_norm = text.replace("\r\n", "\n")

        # 1. Exact match
        if target_norm in text_norm:
            new_text_norm = text_norm.replace(target_norm, repl_norm, 1)
            syntax_err = _validate_python_syntax(file_path, text_norm, new_text_norm)
            if syntax_err:
                return PatchResult(
                    success=False,
                    path=str(file_path),
                    original_lines=len(text.splitlines()),
                    modified_lines=len(text.splitlines()),
                    diff_stat="",
                    error=syntax_err,
                )
            final_out = new_text_norm.replace("\n", newline)
            file_path.write_text(final_out, encoding="utf-8", newline="")
            return PatchResult(
                success=True,
                path=str(file_path),
                original_lines=len(text.splitlines()),
                modified_lines=len(new_text_norm.splitlines()),
                diff_stat="exact match replaced",
            )

        # 2. Fuzzy stripped-lines match (handles indent shifts and internal blank lines)
        target_lines_raw = target_norm.splitlines()
        target_stripped = [line.strip() for line in target_lines_raw]
        doc_lines = text_norm.splitlines()

        matched_start = -1
        matched_end = -1
        n_target = len(target_stripped)

        for i in range(len(doc_lines) - n_target + 1):
            window = [doc_lines[i + j].strip() for j in range(n_target)]
            if window == target_stripped:
                matched_start = i
                matched_end = i + n_target
                break

        # Fallback: match ignoring blank lines if exact line-count window didn't hit
        if matched_start == -1:
            non_empty_target = [l for l in target_stripped if l]
            non_empty_doc = [(idx, line.strip()) for idx, line in enumerate(doc_lines) if line.strip()]
            m = len(non_empty_target)
            for k in range(len(non_empty_doc) - m + 1):
                if [non_empty_doc[k + j][1] for j in range(m)] == non_empty_target:
                    matched_start = non_empty_doc[k][0]
                    matched_end = non_empty_doc[k + m - 1][0] + 1
                    break

        if matched_start != -1:
            replacement_lines = repl_norm.splitlines()
            result_lines = doc_lines[:matched_start] + replacement_lines + doc_lines[matched_end:]
            new_text_norm = "\n".join(result_lines) + ("\n" if had_trailing_nl and result_lines else "")
            syntax_err = _validate_python_syntax(file_path, text_norm, new_text_norm)
            if syntax_err:
                return PatchResult(
                    success=False,
                    path=str(file_path),
                    original_lines=len(doc_lines),
                    modified_lines=len(doc_lines),
                    diff_stat="",
                    error=syntax_err,
                )
            final_out = new_text_norm.replace("\n", newline)
            file_path.write_text(final_out, encoding="utf-8", newline="")
            return PatchResult(
                success=True,
                path=str(file_path),
                original_lines=len(doc_lines),
                modified_lines=len(result_lines),
                diff_stat="fuzzy whitespace match replaced",
            )

        return PatchResult(
            success=False,
            path=str(file_path),
            original_lines=len(doc_lines),
            modified_lines=len(doc_lines),
            diff_stat="",
            error="Target code block could not be located in file (exact or fuzzy match failed)",
        )
