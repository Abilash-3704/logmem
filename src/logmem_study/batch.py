"""`logmem-batch`: a grid of Memory Setups x models x seeds, behind the spending guard.

Makes real model calls and costs money, so it is never part of the test suite:

    uv run logmem-batch --limit 18                 # every registered setup, luna 0-4, sol 0-2
    uv run logmem-batch --setups raw-log --models luna --seeds 0 1 --dry-run

The same command resumes after an interruption: a Run whose artifact is already `complete` is
skipped, an aborted or missing one is run again. Runs go seed by seed, so every Memory Setup has
seeds 0..k before any has k+1 and a spend stop leaves a balanced comparison. The same seeds
are used for every Memory Setup (and therefore the same Question order). Setups that restrict
their models (a model list on the setup) are left out of the other models' grids.
"""

import argparse
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from logmem.background import load_env
from logmem_study import upstream
from logmem_study.ledger import DEFAULT_LEDGER_PATH, SpendingGuard, SpendLimitExceeded
from logmem_study.models import DEFAULT_MODELS_PATH
from logmem_study.run import add_benchmark_arguments, artifact_path, benchmark_choice

DEFAULT_MODELS = ("luna", "sol")
DEFAULT_SEEDS = {"luna": (0, 1, 2, 3, 4), "sol": (0, 1, 2)}
FALLBACK_SEEDS = (0, 1, 2)  # a model with no default, such as terra
DEFAULT_BATCH_LIMIT_USD = 18.0  # the project-wide limit (ledger.py)


@dataclass(frozen=True)
class RunSpec:
    setup: str
    model: str
    seed: int
    database: str | None = None  # BIRD database id; None for CL-bench


def plan_grid(
    setups: list[str],
    models: list[str],
    seeds: list[int] | None = None,
    restrictions: dict[str, tuple[str, ...]] | None = None,
    database: str | None = None,
) -> list[RunSpec]:
    """Every Run of the grid, in execution order. `seeds` None means each model's default."""
    restrictions = restrictions or {}
    specs = []
    for model in models:
        model_seeds = seeds if seeds is not None else DEFAULT_SEEDS.get(model, FALLBACK_SEEDS)
        for seed in model_seeds:
            for setup in setups:
                allowed = restrictions.get(setup)
                if allowed and model not in allowed:
                    continue
                specs.append(RunSpec(setup, model, seed, database))
    return specs


def is_finished(out: Path, spec: RunSpec) -> bool:
    path = artifact_path(out, spec.setup, spec.model, spec.seed, spec.database)
    try:
        return json.loads(path.read_text()).get("status") == "complete"
    except (OSError, ValueError):
        return False


@dataclass
class BatchResult:
    ran: list[RunSpec]
    skipped: list[RunSpec]
    stopped: str | None = None  # the spending guard's message, if it stopped the batch
    remaining: list[RunSpec] | None = None


def run_batch(
    specs: list[RunSpec],
    out: Path,
    guard: SpendingGuard,
    run_one: Callable[[RunSpec], object],
    log: Callable[[str], None] = print,
) -> BatchResult:
    """Run the unfinished specs in order. Stops, without raising, when the guard stops a Run."""
    result = BatchResult([], [])
    pending = []
    for spec in specs:
        (result.skipped if is_finished(out, spec) else pending).append(spec)
    for i, spec in enumerate(pending):
        try:
            guard.check()  # do not even start a Run once the ledger is over its limit
            log(f"[{i + 1}/{len(pending)}] {spec.setup} {spec.model} seed {spec.seed}")
            run_one(spec)
        except SpendLimitExceeded as exc:
            result.stopped = str(exc)
            result.remaining = pending[i:]
            return result
        result.ran.append(spec)
    return result


def main(argv: list[str] | None = None) -> int:
    load_env()
    parser = argparse.ArgumentParser(prog="logmem-batch", description=__doc__.split("\n\n")[0])
    parser.add_argument("--setups", nargs="+", help="Memory Setup names (default: all registered)")
    parser.add_argument("--models", nargs="+", help="default: luna, sol (BIRD: luna)")
    parser.add_argument("--seeds", nargs="+", type=int, help="default: luna 0-4, sol 0-2")
    parser.add_argument("--limit", type=float, default=DEFAULT_BATCH_LIMIT_USD, help="USD")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH)
    parser.add_argument("--models-file", type=Path, default=DEFAULT_MODELS_PATH)
    parser.add_argument("--out", type=Path, default=Path("runs"))
    add_benchmark_arguments(parser)
    parser.add_argument("--dry-run", action="store_true", help="print the plan and exit")
    args = parser.parse_args(argv)
    models = args.models or (["luna"] if args.benchmark == "bird" else list(DEFAULT_MODELS))
    try:
        benchmark = benchmark_choice(args, *models)
    except ValueError as exc:
        parser.error(str(exc))

    ledger, models_file, out = (p.resolve() for p in (args.ledger, args.models_file, args.out))
    out.mkdir(parents=True, exist_ok=True)
    upstream.ensure_on_path()
    from logmem_study import setups

    available = setups.load_setups()
    names = args.setups or [n for n in sorted(available) if not (benchmark.is_bird and n == "icl")]
    unknown = [n for n in names if n not in available]
    if unknown:
        parser.error(f"unknown setups {unknown}; registered: {sorted(available)}")
    restrictions = {n: allowed for n in names if (allowed := setups.allowed_models(available[n]))}
    if benchmark.is_bird and "icl" in names:
        parser.error("the icl setup is CL-bench only; pass --setups without it for BIRD")
    specs = plan_grid(names, models, args.seeds, restrictions, benchmark.tag)
    todo = [s for s in specs if not is_finished(out, s)]
    print(f"{len(specs)} Runs in the grid, {len(specs) - len(todo)} finished, {len(todo)} to run")
    if args.dry_run:
        for s in todo:
            print(f"  {s.setup} {s.model} seed {s.seed}")
        return 0
    if not todo:
        return 0

    from src.tasks.database_exploration.task import DatabaseExploration

    from logmem_study import run, systems
    from logmem_study.clock import SystemClock

    os.chdir(upstream.UPSTREAM_DIR)
    if not benchmark.is_bird:
        DatabaseExploration.setup()
    clock = SystemClock()
    providers: dict[str, object] = {}
    guard = SpendingGuard(ledger, args.limit)
    print(f"ledger {ledger}: ${guard.total_usd:.4f} spent so far, limit ${args.limit:.2f}")

    def run_one(spec: RunSpec):
        if spec.model not in providers:
            providers[spec.model] = systems.build_provider(
                spec.model, clock, ledger, args.limit, models_file
            )
        return run.execute_run(
            spec.setup,
            available[spec.setup],
            spec.seed,
            providers[spec.model],
            clock,
            out,
            benchmark,
        )

    result = run_batch(todo, out, guard, run_one)
    print(f"ran {len(result.ran)}, skipped {len(result.skipped)}; spent ${guard.total_usd:.4f}")
    if result.stopped:
        print(f"\nSTOPPED: {result.stopped}", file=sys.stderr)
        print(f"{len(result.remaining or [])} Runs left; rerun the same command to resume.",
              file=sys.stderr)  # fmt: skip
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
