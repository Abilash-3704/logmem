"""Analysis tracer: published CL-bench logs to per-Question metrics."""

import gzip
import json
import re
from dataclasses import dataclass
from pathlib import Path

_QUESTION_START = re.compile(r"^Question (\d+)/\d+", re.MULTILINE)


def question_number(prompt: str) -> int | None:
    """Return N if the prompt carries a "Question N/40" header line, else None.

    The header is not always the first line: the first step after the Schema Change opens with
    a NOTICE paragraph.
    """
    match = _QUESTION_START.search(prompt)
    return int(match.group(1)) if match else None


@dataclass(frozen=True)
class Step:
    """One agent step: the prompt it saw, the action it took and how long that took."""

    prompt: str
    action: str  # "QUERY" or "ANSWER"
    latency_seconds: float


@dataclass(frozen=True)
class QuestionMetrics:
    number: int
    exploratory_queries: int
    first_step_seconds: float


def per_question_metrics(steps: list[Step]) -> list[QuestionMetrics]:
    """Split a Run's steps into Questions and measure each one.

    A Question starts at the first step whose prompt says "Question N/40" with a new N.
    First-Step Time is that step's latency; the final ANSWER is not an Exploratory Query.
    """
    metrics: list[QuestionMetrics] = []
    current: int | None = None
    queries = 0
    first = 0.0
    for step in steps:
        number = question_number(step.prompt)
        if number is None:
            continue
        if number != current:
            if current is not None:
                metrics.append(QuestionMetrics(current, queries, first))
            current, queries, first = number, 0, step.latency_seconds
        if step.action == "QUERY":
            queries += 1
    if current is not None:
        metrics.append(QuestionMetrics(current, queries, first))
    return metrics


def _fitted_change(values: list[float]) -> float:
    """Least-squares trend across the values, as total change from first to last point."""
    n = len(values)
    mean_x, mean_y = (n - 1) / 2, sum(values) / n
    slope = sum((x - mean_x) * (y - mean_y) for x, y in enumerate(values)) / sum(
        (x - mean_x) ** 2 for x in range(n)
    )
    return slope * (n - 1)


def first_step_growth(metrics: list[QuestionMetrics]) -> tuple[float, float]:
    """Growth in First-Step Time (seconds) within Questions 1-20 and 21-40, fitted separately.

    Never fitted across Question 21, where the Schema Change would show up as growth.
    """
    first = [m.first_step_seconds for m in metrics if m.number <= 20]
    second = [m.first_step_seconds for m in metrics if m.number > 20]
    return _fitted_change(first), _fitted_change(second)


@dataclass(frozen=True)
class LogSummary:
    """Per-Question metrics of one published log, averaged over its Runs."""

    run_count: int
    questions: list[QuestionMetrics]
    exploratory_queries_per_question: float
    first_step_growth: tuple[float, float]


def load_runs(path: Path) -> list[list[Step]]:
    """Read the Runs of a published CL-bench `database_exploration` log (gzipped JSON)."""
    with gzip.open(path, "rt") as f:
        log = json.load(f)
    return [
        [
            Step(
                prompt=s["query"]["prompt"],
                action=s["response"]["action"]["action"],
                latency_seconds=s["timing"]["response_latency_seconds"],
            )
            for s in run["trace"]["interactions"]
        ]
        for run in log["run_traces"]
    ]


def summarise(runs: list[list[Step]]) -> LogSummary:
    """Average each Question's metrics over Runs, then fit growth within each half."""
    per_run = [per_question_metrics(run) for run in runs]
    questions = [
        QuestionMetrics(
            number=same[0].number,
            exploratory_queries=sum(m.exploratory_queries for m in same) / len(same),
            first_step_seconds=sum(m.first_step_seconds for m in same) / len(same),
        )
        for same in zip(*per_run, strict=True)
    ]
    growth_per_run = [first_step_growth(metrics) for metrics in per_run]
    growth = (
        sum(g[0] for g in growth_per_run) / len(runs),
        sum(g[1] for g in growth_per_run) / len(runs),
    )
    return LogSummary(
        run_count=len(runs),
        questions=questions,
        exploratory_queries_per_question=sum(q.exploratory_queries for q in questions)
        / len(questions),
        first_step_growth=growth,
    )


def analyse_log(path: Path) -> LogSummary:
    return summarise(load_runs(path))
