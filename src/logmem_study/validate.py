"""`logmem-validate`: is our Raw Log faithful to Hatchery's `tardigrade_sessions`? ($0)

Compares the scores of our Raw Log Runs (artifacts only; no model call, no network once the
published log is cached) with the published Runs of the same model, using the run-to-run spread of
the published Runs as the yardstick. It is meant for the five Luna Raw Log Runs of the study (#12,
which folds in #6), but takes any model and artifacts.

Rule, fixed before the Runs exist: PASS if our mean score is within 2 x the published run-to-run
standard deviation of the published mean. Otherwise the gap, where it concentrates (by block of
Questions) and the spend are reported, and the cause is for a human to investigate
(docs/faithfulness-gap.md lists the hypotheses so far).
"""

import argparse
import json
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

from logmem_study.analysis import find_artifacts
from logmem_study.hf import MODELS, fetch_log
from logmem_study.scoregap import (
    BLOCKS,
    Run,
    format_score_gap,
    load_question_infos,
    our_runs,
    published_runs,
    same_sequence,
)
from logmem_study.upstream import UPSTREAM_DIR

TOLERANCE_SDS = 2.0
MIN_PUBLISHED_RUNS = 3  # fewer and the published spread means nothing


def run_score(run: Run) -> float:
    return sum(q.reward for q in run) / len(run)


@dataclass(frozen=True)
class Validation:
    our_scores: list[float]
    published_scores: list[float]
    our_mean: float
    published_mean: float
    published_sd: float
    tolerance: float
    gap: float  # published - ours
    inside_published_range: bool
    block_gaps: dict[str, float]
    spend_usd: float

    @property
    def passed(self) -> bool:
        return abs(self.gap) <= self.tolerance


def validate(ours: list[Run], published: list[Run], spend_usd: float = 0.0) -> Validation:
    if not ours:
        raise ValueError("no complete Runs of ours to validate")
    if len(published) < MIN_PUBLISHED_RUNS:
        raise ValueError(f"need at least {MIN_PUBLISHED_RUNS} published Runs for a spread")
    mine = [run_score(r) for r in ours]
    theirs = [run_score(r) for r in published]
    our_mean, pub_mean = statistics.fmean(mine), statistics.fmean(theirs)
    sd = statistics.stdev(theirs)

    def block_mean(runs: list[Run], lo: int, hi: int) -> float:
        rewards = [q.reward for r in runs for q in r if lo <= q.number <= hi]
        return statistics.fmean(rewards)

    return Validation(
        our_scores=mine,
        published_scores=theirs,
        our_mean=our_mean,
        published_mean=pub_mean,
        published_sd=sd,
        tolerance=TOLERANCE_SDS * sd,
        gap=pub_mean - our_mean,
        inside_published_range=min(theirs) <= our_mean <= max(theirs),
        block_gaps={
            f"{lo}-{hi}": block_mean(published, lo, hi) - block_mean(ours, lo, hi)
            for lo, hi in BLOCKS
        },
        spend_usd=spend_usd,
    )


def format_validation(v: Validation, same_questions: bool, model: str) -> str:
    def scores(values: list[float]) -> str:
        return " ".join(f"{s:.3f}" for s in values)

    worst = max(v.block_gaps, key=lambda k: abs(v.block_gaps[k]))
    lines = [
        f"Raw Log validation, {model}: ours {len(v.our_scores)} Run(s), "
        f"published {len(v.published_scores)} Run(s)",
        f"  ours:      {scores(v.our_scores)}  mean {v.our_mean:.3f}",
        f"  published: {scores(v.published_scores)}  mean {v.published_mean:.3f}  "
        f"sd {v.published_sd:.3f}",
        f"  gap (published - ours): {v.gap:+.3f}; tolerance {TOLERANCE_SDS:g} x sd = "
        f"{v.tolerance:.3f}",
        f"  our mean inside the published range: {v.inside_published_range}",
        "  gap by block of Questions: "
        + ", ".join(f"{k} {g:+.3f}" for k, g in v.block_gaps.items()),
        f"  same Question sequences for the shared run indices: {same_questions}",
        f"  spend recorded in our artifacts: ${v.spend_usd:.4f}",
    ]
    if v.passed:
        lines.append("RESULT: PASS (within the published run-to-run spread)")
    else:
        lines += [
            f"RESULT: GAP {v.gap:+.3f}, larger than the tolerance; it concentrates in Questions "
            f"{worst} ({v.block_gaps[worst]:+.3f}).",
            "  Cause not decided here: see docs/faithfulness-gap.md and `logmem-analyze "
            "--score-gap` for the breakdown.",
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="logmem-validate",
        description="Compare our Raw Log Run scores with the published ones.",
    )
    parser.add_argument("--artifacts", type=Path, nargs="+", required=True)
    parser.add_argument("--model", choices=sorted(MODELS), default="luna")
    parser.add_argument(
        "--questions-dir", type=Path, default=UPSTREAM_DIR / "data" / "database_exploration"
    )
    parser.add_argument("--cache-dir", type=Path, default=Path(".cache/hf-logs"))
    parser.add_argument("--details", action="store_true", help="also print the full score-gap")
    args = parser.parse_args(argv)

    artifacts = []
    for path in find_artifacts(args.artifacts):
        a = json.loads(path.read_text())
        if (
            a.get("memory_setup") == "raw-log"
            and a.get("model_alias") == args.model
            and a.get("benchmark") == "database_exploration"
            and a.get("status") == "complete"
        ):
            artifacts.append(a)
    if not artifacts:
        parser.error(f"no complete raw-log {args.model} database_exploration artifacts found")
    artifacts.sort(key=lambda a: a["seed"])
    pre, post = load_question_infos(args.questions_dir)
    known = {q.question_id: q for q in pre + post}
    ours = our_runs(artifacts, pre, post)
    published = published_runs(fetch_log(args.cache_dir, args.model, "raw-log"), known)
    spend = sum(sum(a["cost_usd"].values()) for a in artifacts)
    result = validate(ours, published, spend)
    print(format_validation(result, same_sequence(ours, published), args.model))
    if args.details:
        print("\n" + format_score_gap(ours, published))
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
