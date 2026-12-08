"""Tests for Harness² Propose–Probe–Compose Recursive Architecture in TOWIU."""

import pytest
from pathlib import Path
from towiu.config import HarnessConfig
from towiu.meta_harness import RecursiveMetaHarness, HarnessProposal, ExperientialMemory

@pytest.mark.asyncio
async def test_meta_harness_proposal_fallback(tmp_path: Path):
    cfg = HarnessConfig(workspace_root=str(tmp_path))
    meta = RecursiveMetaHarness(cfg)

    # Propose fallback verification: the generalist candidate always exists,
    # seeded with recommended tools, even when no provider is reachable.
    proposals = await meta.propose_harness_adaptation("Refactor legacy database connection pool")
    assert isinstance(proposals, list) and len(proposals) == meta.k
    assert all(isinstance(p, HarnessProposal) for p in proposals)
    assert "read_file" in proposals[0].recommended_tools

@pytest.mark.asyncio
async def test_experiential_memory_persistence(tmp_path: Path):
    cfg = HarnessConfig(workspace_root=str(tmp_path))
    meta = RecursiveMetaHarness(cfg)
    
    meta.memory.successful_patterns.append({
        "task_type": "Django ORM optimization",
        "key_insight": "Use select_related and index verification",
        "tools_used": ["read_file", "patch_file_content"],
    })
    meta._save_memory()
    
    assert meta.memory_file.exists()
    
    # Reload in fresh instance
    meta2 = RecursiveMetaHarness(cfg)
    assert len(meta2.memory.successful_patterns) == 1
    assert meta2.memory.successful_patterns[0]["task_type"] == "Django ORM optimization"
