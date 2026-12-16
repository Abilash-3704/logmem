"""`logmem-run`: manually triggered Runs of a Memory Setup on CL-bench `database_exploration`.

Makes real model calls and costs money, so it is never part of the test suite. Run it by hand:

    OPENAI_API_KEY=... uv run logmem-run --setup raw-log --model terra --runs 3 --limit 2

Run i uses seed (first-seed + i). Seed 0 is the benchmark's canonical order; other seeds shuffle
Questions within the pre-change and post-change halves only, so the Schema Change always falls
before Question 21. The same seeds give the same order for every Memory Setup.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from logmem_study import upstream
from logmem_study.ledger import DEFAULT_LEDGER_PATH, SpendLimitExceeded
from logmem_study.models import DEFAULT_MODEL, DEFAULT_MODELS_PATH

DEFAULT_LIMIT_USD = 2.0  # the Week-1 gate; the project-wide default is 18 (ledger.py)
SETUPS = {
    "no-memory": "logmem_no_memory",
    "raw-log": "logmem_raw_log",
    "fact-sheet": "logmem_fact_sheet",
}
BENCHMARK = "database_exploration"
VARIANT = "schema_drift"


def artifact_path(out: Path, setup: str, model: str, seed: int) -> Path:
    return out / f"{setup}_{model}_seed{seed}.json"


def merge_task_result(artifact: dict, result) -> dict:
    """Add the task's per-Question reward and correctness to the system's artifact."""
    outcomes = sorted(result.instance_outcomes, key=lambda o: o.instance_index)
    for question, outcome in zip(artifact["questions"], outcomes, strict=False):
        question["reward"] = outcome.reward
        question["correct"] = outcome.success
    artifact["score"] = result.score
    artifact["accuracy"] = result.metrics.get("accuracy")
    return artifact


def main(argv: list[str] | None = None) -> int:
    load_dotenv()  # reads OPENAI_API_KEY from ./.env if present; real env vars win
    parser = argparse.ArgumentParser(prog="logmem-run", description=__doc__.split("\n\n")[0])
    parser.add_argument("--setup", choices=sorted(SETUPS), default="raw-log")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="luna (default), terra or sol")
    parser.add_argument("--runs", type=int, default=1, help="number of Runs")
    parser.add_argument("--first-seed", type=int, default=0)
    parser.add_argument("--limit", type=float, default=DEFAULT_LIMIT_USD, help="spend limit, USD")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH)
    parser.add_argument("--models-file", type=Path, default=DEFAULT_MODELS_PATH)
    parser.add_argument("--out", type=Path, default=Path("runs"))
    args = parser.parse_args(argv)

    # Resolve our own paths before the working directory moves into the upstream repository
    # (the benchmark's variant config uses repo-relative paths).
    ledger, models_file, out = (p.resolve() for p in (args.ledger, args.models_file, args.out))
    out.mkdir(parents=True, exist_ok=True)

    upstream.ensure_on_path()
    from src.runtime.runner import run_task
    from src.tasks.database_exploration.task import DatabaseExploration

    from logmem_study import systems
    from logmem_study.clock import SystemClock

    os.chdir(upstream.UPSTREAM_DIR)
    DatabaseExploration.setup()  # downloads the two databases on first use, if missing

    clock = SystemClock()
    system_class = {
        "no-memory": systems.NoMemorySystem,
        "raw-log": systems.RawLogSystem,
        "fact-sheet": systems.FactSheetSystem,
    }[args.setup]
    provider = systems.build_provider(args.model, clock, ledger, args.limit, models_file)
    print(f"ledger {ledger}: ${provider.guard.total_usd:.4f} spent so far, limit ${args.limit:.2f}")

    for i in range(args.runs):
        seed = args.first_seed + i
        system = system_class(provider=provider, clock=clock)
        task = DatabaseExploration(variant=VARIANT, run_index=seed)
        header = {
            "benchmark": BENCHMARK,
            "memory_setup": args.setup,
            "model_alias": args.model,
            "seed": seed,
        }
        try:
            result = run_task(task, system, show_progress=False, verbose_logging=True)
        except SpendLimitExceeded as exc:
            partial = {**system.get_run_artifacts(), **header, "status": "aborted_spend_limit"}
            artifact_path(out, args.setup, args.model, seed).write_text(json.dumps(partial))
            print(f"\nSTOPPED: {exc}", file=sys.stderr)
            return 2
        artifact = {**system.get_run_artifacts(), **header, "status": "complete"}
        merge_task_result(artifact, result)
        path = artifact_path(out, args.setup, args.model, seed)
        path.write_text(json.dumps(artifact, indent=1))
        print(
            f"run {i + 1}/{args.runs} seed {seed}: score {result.score:.3f}, "
            f"spent ${provider.guard.total_usd:.4f} -> {path}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
