"""`logmem-analyze`: per-Question metrics from Hatchery's published CL-bench logs."""

import argparse
from pathlib import Path

from logmem_study.analysis import (
    ArtifactSummary,
    LogSummary,
    analyse_log,
    find_artifacts,
    load_run_artifact,
    summarise_artifacts,
)
from logmem_study.hf import MODELS, SYSTEMS, fetch_log


def format_summary(summary: LogSummary) -> str:
    b1, b2, b3, b4 = summary.block_means
    lines = [
        f"{'Question':>8} {'Exploratory Queries':>20} {'First-Step Time (s)':>20}",
        *(
            f"{q.number:>8} {q.exploratory_queries:>20.2f} {q.first_step_seconds:>20.1f}"
            for q in summary.questions
        ),
        "",
        f"Runs averaged: {summary.run_count}",
        f"Exploratory Queries per Question: {summary.exploratory_queries_per_question:.3f}",
        "Mean First-Step Time by block of Questions (seconds):",
        f"  Questions 1-10:  {b1:.1f}",
        f"  Questions 11-20: {b2:.1f}",
        f"  Questions 21-30: {b3:.1f}",
        f"  Questions 31-40: {b4:.1f}",
        "Growth in First-Step Time (difference of block means within each half):",
        f"  Questions 1-20  (mean 11-20 minus mean 1-10):  {summary.first_step_growth[0]:+.1f}",
        f"  Questions 21-40 (mean 31-40 minus mean 21-30): {summary.first_step_growth[1]:+.1f}",
        "Secondary: fitted change over 20 questions (slope x 19):",
        f"  Questions 1-20:  {summary.fitted_change[0]:+.1f}",
        f"  Questions 21-40: {summary.fitted_change[1]:+.1f}",
    ]
    return "\n".join(lines)


def format_artifact_summary(summary: ArtifactSummary) -> str:
    lines = [
        f"Runs: {summary.run_count} ({summary.incomplete_runs} incomplete)",
    ]
    if summary.score_mean is not None:
        lines.append(
            f"Score: mean {summary.score_mean:.3f} "
            f"(min {summary.score_min:.3f}, max {summary.score_max:.3f})"
        )
    lines += [
        f"Exploratory Queries per Question: {summary.exploratory_queries_per_question:.2f}",
        "Memory Time as a share of First-Step Time, by block of Questions:",
        f"{'Questions':>10} {'First-Step (s)':>15} {'Memory (s)':>11} {'Share':>7}",
        *(
            f"{b.label:>10} {b.first_step_seconds:>15.1f} {b.memory_seconds:>11.1f} "
            f"{b.memory_share:>7.1%}"
            for b in summary.blocks
        ),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="logmem-analyze", description=__doc__)
    parser.add_argument("--model", choices=sorted(MODELS), help="published log: model")
    parser.add_argument("--setup", choices=sorted(SYSTEMS), help="published log: Memory Setup")
    parser.add_argument(
        "--artifacts",
        nargs="+",
        type=Path,
        help="our Run artifacts (files or directories): Memory Time share of First-Step Time",
    )
    parser.add_argument("--cache-dir", type=Path, default=Path(".cache/hf-logs"))
    args = parser.parse_args(argv)
    if args.artifacts:
        runs = [load_run_artifact(p) for p in find_artifacts(args.artifacts)]
        print(format_artifact_summary(summarise_artifacts(runs)))
        return
    if not (args.model and args.setup):
        parser.error("give --artifacts, or both --model and --setup for a published log")
    path = fetch_log(args.cache_dir, args.model, args.setup)
    print(format_summary(analyse_log(path)))


if __name__ == "__main__":
    main()
