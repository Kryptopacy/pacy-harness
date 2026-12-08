"""Standard Benchmark Runner: Evaluates real HumanEval coding problems using the Agent Harness."""

import asyncio
import os
import re
from pathlib import Path
from datasets import load_dataset
from towiu.agent import AgentEngine
from towiu.config import HarnessConfig, ModelProviderConfig

async def run_humaneval_benchmark(num_problems: int = 5):
    print("=" * 65)
    print("🏆 RUNNING OFFICIAL STANDARD HUMANEVAL CODING BENCHMARK")
    print(f"   Target: {num_problems} Official OpenAI HumanEval Problem Instances")
    print("=" * 65)

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise SystemExit("Set GEMINI_API_KEY to run HumanEval benchmarks.")
    config = HarnessConfig(
        workspace_root=str(Path.cwd().resolve()),
        default_model=ModelProviderConfig(
            provider_id="gemini-humaneval",
            name="Google Gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            api_key=api_key,
            model_name="gemini-3.8-flash",
            max_tokens=2048,
        )
    )

    agent = AgentEngine(config)
    print("\nLoading official HumanEval dataset...")
    ds = load_dataset("openai/openai_humaneval", split="test")

    passed_count = 0
    total_count = min(num_problems, len(ds))

    for idx in range(total_count):
        item = ds[idx]
        task_id = item["task_id"]
        prompt = item["prompt"]
        test_code = item["test"]
        entry_point = item["entry_point"]

        print(f"\n[{idx+1}/{total_count}] Evaluating {task_id} (Function: `{entry_point}`)...")

        agent_prompt = f"""Complete the following Python function. Return ONLY the valid Python code for the function implementation, enclosed within ```python and ```.

{prompt}
"""
        messages = [{"role": "user", "content": agent_prompt}]
        convo = await agent.run_turn(messages, max_iterations=2)
        response_text = convo[-1].get("content", "")

        # Extract python code
        match = re.search(r"```python\s*(.*?)\s*```", response_text, re.DOTALL)
        if match:
            code_solution = match.group(1)
        else:
            code_solution = response_text

        # Prepare sandbox test verification
        test_script = f"""
import sys

{code_solution}

{test_code}

check({entry_point})
sys.exit(0)
"""
        test_file = Path(f"test_{entry_point}.py")
        test_file.write_text(test_script, encoding="utf-8")

        # Execute test inside subprocess
        import sys
        proc = await asyncio.create_subprocess_shell(
            f'"{sys.executable}" -B "{test_file}"',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()

        if proc.returncode == 0:
            print(f"  ✓ {task_id} PASSED (All official assertions passed)")
            passed_count += 1
        else:
            err = stderr.decode("utf-8", errors="replace").strip()
            print(f"  ✗ {task_id} FAILED: {err.splitlines()[-1] if err else 'Unknown assertion error'}")

        if test_file.exists():
            test_file.unlink()

    pass_rate = (passed_count / total_count) * 100
    print("\n" + "=" * 65)
    print(f"📊 HUMANEVAL BENCHMARK RESULTS: {passed_count}/{total_count} PASSED ({pass_rate:.1f}%)")
    print("=" * 65)

if __name__ == "__main__":
    asyncio.run(run_humaneval_benchmark(num_problems=5))
