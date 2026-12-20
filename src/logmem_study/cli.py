"""`logmem-analyze`: per-Question metrics from Hatchery's published CL-bench logs."""

import argparse
import json
from pathlib import Path

from logmem_study.analysis import (
    ArtifactSummary,
    LogSummary,
    analyse_log,
    find_artifacts,
    load_run_artifact,
    summarise_by_setup,
)
from logmem_study.hf import MODELS, SYSTEMS, fetch_log
from logmem_study.results import format_results_table, plot_first_step_time, result_rows
from logmem_study.scoregap import (
    format_score_gap,
    load_question_infos,
    our_runs,
    published_runs,
    question_order,
)
from logmem_study.upstream import UPSTREAM_DIR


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


def _num(value: float | None, spec: str) -> str:
    return "n/a" if value is None else format(value, spec)


def format_artifact_summary(summary: ArtifactSummary) -> str:
    lines = [
        f"== {summary.label}: {summary.run_count} Run(s) ({summary.incomplete_runs} incomplete) ==",
    ]
    if summary.score_mean is not None:
        lines.append(
            f"Score: mean {summary.score_mean:.3f} "
            f"(min {summary.score_min:.3f}, max {summary.score_max:.3f})"
        )
    lines += [
        f"Exploratory Queries per Question: {summary.exploratory_queries_per_question:.2f}",
        "Memory overhead = latency of the model turns that issued memory tool calls",
        "  + tool execution time. Block means over Questions; share is of First-Step Time.",
        f"{'Questions':<9} {'Memory calls':>12} {'Turns before':>12} {'First-Step':>10} "
        f"{'Memory ovh':>10} {'Tool exec':>9} {'Share':>7} {'Ovh, all steps':>14}",
        f"{'':<9} {'per Question':>12} {'1st action':>12} {'(s)':>10} {'(s)':>10} {'(s)':>9} "
        f"{'':>7} {'(s)':>14}",
        *(
            f"{b.label:<9} {_num(b.memory_calls, '.2f'):>12} "
            f"{_num(b.turns_before_first_action, '.2f'):>12} {b.first_step_seconds:>10.1f} "
            f"{_num(b.memory_overhead_seconds, '.1f'):>10} {b.tool_seconds:>9.2f} "
            f"{_num(b.memory_share, '.1%'):>7} {_num(b.question_overhead_seconds, '.1f'):>14}"
            for b in summary.blocks
        ),
    ]
    total = sum(b.questions for b in summary.blocks)
    computed = sum(b.overhead_questions for b in summary.blocks)
    if computed < total:
        lines.append(
            f"Memory overhead not computable for {total - computed} of {total} Questions: the "
            "artifact has no per-model-turn latency and its model_calls cannot be matched to "
            "steps (n/a above; Tool exec is still the measured tool execution time)."
        )
    if summary.derived_questions:
        lines.append(
            f"{summary.derived_questions} Questions predate per-turn recording: their turns were "
            "recovered by matching model_calls to step latencies (a step's last turn is its "
            "action; steps whose extra turns cannot be told apart from nudges are n/a)."
        )
    return "\n".join(lines)


def format_side_by_side(summaries: list[ArtifactSummary]) -> str:
    """Mean First-Step Time per block, one column per Memory Setup."""
    width = max(10, *(len(s.label) for s in summaries)) + 1
    lines = [
        "Mean First-Step Time (s) by block of Questions, per setup:",
        f"{'Questions':<10}" + "".join(f"{s.label:>{width}}" for s in summaries),
        *(
            f"{block.label:<10}"
            + "".join(f"{s.blocks[i].first_step_seconds:>{width}.1f}" for s in summaries)
            for i, block in enumerate(summaries[0].blocks)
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
        help="our Run artifacts (files or directories): memory overhead and its share of "
        "First-Step Time; several setups are shown side by side",
    )
    parser.add_argument(
        "--results",
        action="store_true",
        help="with --artifacts: results tables per Benchmark, Memory Setup and model (markdown)",
    )
    parser.add_argument(
        "--chart", type=Path, help="with --artifacts: write the First-Step Time chart (PNG) here"
    )
    parser.add_argument("--chart-model", default="luna", help="model alias the chart shows")
    parser.add_argument(
        "--staleness",
        action="store_true",
        help="with --artifacts: silent staleness (items_g2.prc after the Schema Change)",
    )
    parser.add_argument(
        "--score-gap",
        action="store_true",
        help="with --artifacts, --model and --setup: score by block, difficulty and category, "
        "our Runs versus the published log",
    )
    parser.add_argument(
        "--questions-dir",
        type=Path,
        default=UPSTREAM_DIR / "data" / "database_exploration",
        help="upstream question files (to recover our Questions' ids and difficulty)",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="with --artifacts: the full CL-bench write-up (accuracy, queries, timing, staleness)",
    )
    parser.add_argument(
        "--drops",
        action="store_true",
        help="with --artifacts: accuracy Q1-20 vs Q21-40 per setup and model, raw-log as control",
    )
    parser.add_argument(
        "--charts",
        type=Path,
        help="with --artifacts: write the write-up charts (PNG + data CSV) into this directory",
    )
    parser.add_argument("--cache-dir", type=Path, default=Path(".cache/hf-logs"))
    args = parser.parse_args(argv)
    if args.drops or args.charts:
        if not args.artifacts:
            parser.error("--drops and --charts need --artifacts")
        artifacts = [json.loads(p.read_text()) for p in find_artifacts(args.artifacts)]
        if args.drops:
            from logmem_study.report import format_drops

            print(format_drops(artifacts))
        if args.charts:
            from logmem_study.charts import write_charts

            for path in write_charts(artifacts, args.charts, args.chart_model):
                print(f"chart data: {path}")
        return
    if args.report:
        if not args.artifacts:
            parser.error("--report needs --artifacts")
        from logmem_study.report import format_report

        artifacts = [json.loads(p.read_text()) for p in find_artifacts(args.artifacts)]
        print(format_report(artifacts, args.questions_dir))
        return
    if args.staleness:
        if not args.artifacts:
            parser.error("--staleness needs --artifacts")
        from logmem_study.staleness import format_staleness, measure, v2_question_ids

        pre, post = load_question_infos(args.questions_dir)
        v2 = v2_question_ids(args.questions_dir / "questions_post_drift.json")
        rows = []
        for path in find_artifacts(args.artifacts):
            artifact = json.loads(path.read_text())
            if artifact.get("benchmark") == "database_exploration":
                order = question_order(pre, post, artifact["seed"])
                rows.append(measure(artifact, order, v2))
        print(format_staleness(rows))
        return
    if args.score_gap:
        if not (args.artifacts and args.model and args.setup):
            parser.error("--score-gap needs --artifacts, --model and --setup")
        pre, post = load_question_infos(args.questions_dir)
        artifacts = [json.loads(p.read_text()) for p in find_artifacts(args.artifacts)]
        ours = our_runs(artifacts, pre, post)
        known = {q.question_id: q for q in pre + post}
        published = published_runs(fetch_log(args.cache_dir, args.model, args.setup), known)
        print(format_score_gap(ours, published))
        return
    if args.artifacts:
        runs = [load_run_artifact(p) for p in find_artifacts(args.artifacts)]
        if args.results or args.chart:
            if args.results:
                print(format_results_table(result_rows(runs)))
            if args.chart:
                print(f"chart: {plot_first_step_time(runs, args.chart_model, args.chart)}")
            return
        summaries = summarise_by_setup(runs)
        print("\n\n".join(format_artifact_summary(s) for s in summaries))
        if len(summaries) > 1:
            print("\n" + format_side_by_side(summaries))
        return
    if not (args.model and args.setup):
        parser.error("give --artifacts, or both --model and --setup for a published log")
    path = fetch_log(args.cache_dir, args.model, args.setup)
    print(format_summary(analyse_log(path)))


if __name__ == "__main__":
    main()
