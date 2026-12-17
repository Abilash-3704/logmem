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
from dataclasses import dataclass
from pathlib import Path

from logmem.background import load_env
from logmem_study import upstream
from logmem_study.ledger import DEFAULT_LEDGER_PATH, SpendLimitExceeded
from logmem_study.models import DEFAULT_MODEL, DEFAULT_MODELS_PATH

DEFAULT_LIMIT_USD = 2.0  # the Week-1 gate; the project-wide default is 18 (ledger.py)
BENCHMARK = "database_exploration"
VARIANT = "schema_drift"


@dataclass(frozen=True)
class BenchmarkChoice:
    """CL-bench `database_exploration` (the default) or BIRD Mini-Dev in Exploration Mode."""

    name: str = BENCHMARK  # "database_exploration" or "bird"
    database: str | None = None  # BIRD db_id
    root: Path | None = None  # unpacked Mini-Dev package (dev_databases/...)
    questions: Path | None = None  # mini_dev_sqlite.jsonl
    num_questions: int | None = None  # first N Questions only (smoke runs); None = all
    evidence: bool = False  # include BIRD's `evidence` hint in each Question (default: no hint)

    @property
    def is_bird(self) -> bool:
        return self.name == "bird"

    @property
    def tag(self) -> str | None:
        """Names the BIRD variant in artifact files and labels: the database, plus `-hint`."""
        if not self.is_bird:
            return None
        return f"{self.database}-hint" if self.evidence else self.database

    @property
    def label(self) -> str:
        """The `benchmark` field of the run artifact."""
        return f"bird_exploration/{self.tag}" if self.is_bird else self.name


def add_benchmark_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--benchmark", choices=[BENCHMARK, "bird"], default=BENCHMARK)
    parser.add_argument("--database", help="BIRD database id, e.g. formula_1")
    parser.add_argument("--bird-root", type=Path, help="unpacked Mini-Dev package (bird/README.md)")
    parser.add_argument(
        "--bird-questions", type=Path, help="default: <bird-root>/mini_dev_sqlite.jsonl"
    )
    parser.add_argument(
        "--bird-evidence",
        action="store_true",
        help="BIRD: include the `evidence` hint (default off: it names real columns and tables)",
    )
    parser.add_argument(
        "--bird-num-questions", type=int, help="BIRD: use only the first N Questions (smoke runs)"
    )


def benchmark_choice(args, *models: str) -> BenchmarkChoice:
    """The Benchmark chosen on the command line; ValueError says what is wrong with it."""
    if args.benchmark != "bird":
        return BenchmarkChoice()
    if not args.database or not args.bird_root:
        raise ValueError("--benchmark bird needs --database and --bird-root (see bird/README.md)")
    if any(m != "luna" for m in models):
        raise ValueError("BIRD Exploration Mode runs on Luna only (spec)")
    root = Path(args.bird_root).resolve()
    questions = Path(args.bird_questions or root / "mini_dev_sqlite.jsonl").resolve()
    return BenchmarkChoice(
        "bird",
        args.database,
        root,
        questions,
        getattr(args, "bird_num_questions", None),
        getattr(args, "bird_evidence", False),
    )


def artifact_path(
    out: Path, setup: str, model: str, seed: int, database: str | None = None
) -> Path:
    prefix = f"bird_{database}_" if database else ""
    return out / f"{prefix}{setup}_{model}_seed{seed}.json"


def merge_task_result(artifact: dict, result) -> dict:
    """Add the task's per-Question reward and correctness to the system's artifact."""
    outcomes = sorted(result.instance_outcomes, key=lambda o: o.instance_index)
    for question, outcome in zip(artifact["questions"], outcomes, strict=False):
        question["reward"] = outcome.reward
        question["correct"] = outcome.success
    artifact["score"] = result.score
    artifact["accuracy"] = result.metrics.get("accuracy")
    return artifact


def write_artifact(path: Path, artifact: dict) -> None:
    """Atomic, so an interrupted batch never leaves a half-written file that looks finished."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(artifact, indent=1))
    tmp.replace(path)


def execute_run(
    setup: str,
    system_class: type,
    seed: int,
    provider,
    clock,
    out: Path,
    benchmark: BenchmarkChoice = BenchmarkChoice(),
) -> Path:
    """One Run of one Memory Setup on one seed; writes its artifact and returns the path.

    Needs the upstream harness on `sys.path` and the working directory in the upstream repo. On a
    spending-guard stop it writes the partial artifact (status `aborted_spend_limit`) and
    re-raises `SpendLimitExceeded`.
    """
    from src.runtime.runner import run_task
    from src.tasks.database_exploration.task import DatabaseExploration

    if benchmark.is_bird:
        from logmem_study.bird import BirdExploration, database_path

        system = system_class(provider=provider, clock=clock, benchmark="bird")
        task = BirdExploration(
            db_path=str(database_path(benchmark.root, benchmark.database)),
            questions_path=str(benchmark.questions),
            db_id=benchmark.database,
            num_instances=benchmark.num_questions,
            use_evidence=benchmark.evidence,
            run_index=seed,
        )
    else:
        system = system_class(provider=provider, clock=clock)
        task = DatabaseExploration(variant=VARIANT, run_index=seed)
    header = {
        "benchmark": benchmark.label,
        "memory_setup": setup,
        "model_alias": provider.model.alias,
        "seed": seed,
    }
    path = artifact_path(out, setup, provider.model.alias, seed, benchmark.tag)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = run_task(task, system, show_progress=False, verbose_logging=True)
    except SpendLimitExceeded:
        partial = {**system.get_run_artifacts(), **header, "status": "aborted_spend_limit"}
        write_artifact(path, partial)
        raise
    artifact = {**system.get_run_artifacts(), **header, "status": "complete"}
    write_artifact(path, merge_task_result(artifact, result))
    return path


def main(argv: list[str] | None = None) -> int:
    load_env()  # OPENAI_API_KEY from ./.env if present; real env vars win
    parser = argparse.ArgumentParser(prog="logmem-run", description=__doc__.split("\n\n")[0])
    parser.add_argument("--setup", default="raw-log", help="Memory Setup name (see logmem-batch)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="luna (default), terra or sol")
    parser.add_argument("--runs", type=int, default=1, help="number of Runs")
    parser.add_argument("--first-seed", type=int, default=0)
    parser.add_argument("--limit", type=float, default=DEFAULT_LIMIT_USD, help="spend limit, USD")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH)
    parser.add_argument("--models-file", type=Path, default=DEFAULT_MODELS_PATH)
    parser.add_argument("--out", type=Path, default=Path("runs"))
    add_benchmark_arguments(parser)
    args = parser.parse_args(argv)
    try:
        benchmark = benchmark_choice(args, args.model)
    except ValueError as exc:
        parser.error(str(exc))

    # Resolve our own paths before the working directory moves into the upstream repository
    # (the benchmark's variant config uses repo-relative paths).
    ledger, models_file, out = (p.resolve() for p in (args.ledger, args.models_file, args.out))
    out.mkdir(parents=True, exist_ok=True)

    upstream.ensure_on_path()
    from src.tasks.database_exploration.task import DatabaseExploration

    from logmem_study import setups, systems
    from logmem_study.clock import SystemClock

    available = setups.load_setups()
    if args.setup not in available:
        parser.error(f"unknown --setup {args.setup!r}; registered: {sorted(available)}")
    system_class = available[args.setup]
    allowed = setups.allowed_models(system_class)
    if allowed and args.model not in allowed:
        parser.error(f"setup {args.setup!r} runs only on {', '.join(allowed)}")
    if benchmark.is_bird and args.setup == "icl":
        parser.error("the icl setup is CL-bench only (upstream's own prompt)")

    os.chdir(upstream.UPSTREAM_DIR)
    if not benchmark.is_bird:
        DatabaseExploration.setup()  # downloads the two databases on first use, if missing

    clock = SystemClock()
    provider = systems.build_provider(args.model, clock, ledger, args.limit, models_file)
    print(f"ledger {ledger}: ${provider.guard.total_usd:.4f} spent so far, limit ${args.limit:.2f}")

    for i in range(args.runs):
        seed = args.first_seed + i
        try:
            path = execute_run(args.setup, system_class, seed, provider, clock, out, benchmark)
        except SpendLimitExceeded as exc:
            print(f"\nSTOPPED: {exc}", file=sys.stderr)
            return 2
        print(
            f"run {i + 1}/{args.runs} seed {seed}: spent ${provider.guard.total_usd:.4f} -> {path}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
