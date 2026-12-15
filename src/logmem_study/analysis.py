"""Analysis tracer: published CL-bench logs to per-Question metrics."""

import gzip
import json
import re
from dataclasses import dataclass
from pathlib import Path

_HEADER = re.compile(r"Question (\d+)/40")


def question_header_number(prompt: str) -> int | None:
    """The N of the first "Question N/40" header anywhere in the prompt, if any."""
    match = _HEADER.search(prompt)
    return int(match.group(1)) if match else None


def is_question_start(prompt: str, previous_prompt: str | None) -> bool:
    """A step starts a new Question when its prompt contains a "Question N/40" header whose N
    differs from the previous step's N.

    The header may follow other text: the first step after the Schema Change carries a NOTICE
    paragraph before it, and that step is the first step of Question 21.
    """
    number = question_header_number(prompt)
    if number is None:
        return False
    return previous_prompt is None or number != question_header_number(previous_prompt)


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

    Questions are numbered by position within the Run (1-40), not by the number in the prompt.
    First-Step Time is the latency of a Question's first step; the final ANSWER is not an
    Exploratory Query.
    """
    metrics: list[QuestionMetrics] = []
    previous: str | None = None
    queries = 0
    first = 0.0
    started = False
    for step in steps:
        if is_question_start(step.prompt, previous):
            if started:
                metrics.append(QuestionMetrics(len(metrics) + 1, queries, first))
            started, queries, first = True, 0, step.latency_seconds
        previous = step.prompt
        if started and step.action == "QUERY":
            queries += 1
    if started:
        metrics.append(QuestionMetrics(len(metrics) + 1, queries, first))
    return metrics


def _ols_change(values: list[float]) -> float:
    """OLS slope per Question times (n - 1): fitted change over the half."""
    n = len(values)
    mean_x, mean_y = (n - 1) / 2, sum(values) / n
    slope = sum((x - mean_x) * (y - mean_y) for x, y in enumerate(values)) / sum(
        (x - mean_x) ** 2 for x in range(n)
    )
    return slope * (n - 1)


def block_means(metrics: list[QuestionMetrics]) -> tuple[float, float, float, float]:
    """Mean First-Step Time over Questions 1-10, 11-20, 21-30 and 31-40."""

    def mean(low: int, high: int) -> float:
        values = [m.first_step_seconds for m in metrics if low <= m.number <= high]
        return sum(values) / len(values)

    return mean(1, 10), mean(11, 20), mean(21, 30), mean(31, 40)


def first_step_growth(metrics: list[QuestionMetrics]) -> tuple[float, float]:
    """Primary growth metric: mean(11-20) - mean(1-10) and mean(31-40) - mean(21-30).

    Never computed across the Q20/Q21 boundary, where the Schema Change would show up as growth.
    """
    b1, b2, b3, b4 = block_means(metrics)
    return b2 - b1, b4 - b3


def fitted_change(metrics: list[QuestionMetrics]) -> tuple[float, float]:
    """Secondary: OLS fitted change over 20 questions (slope x 19), within Q1-20 and Q21-40."""
    first = [m.first_step_seconds for m in metrics if m.number <= 20]
    second = [m.first_step_seconds for m in metrics if m.number > 20]
    return _ols_change(first), _ols_change(second)


@dataclass(frozen=True)
class LogSummary:
    """Per-Question metrics of one published log, pooled over its Runs by position."""

    run_count: int
    questions: list[QuestionMetrics]
    exploratory_queries_per_question: float
    block_means: tuple[float, float, float, float]
    first_step_growth: tuple[float, float]
    fitted_change: tuple[float, float]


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
    """Average each Question's metrics over Runs, then derive block means and growth."""
    per_run = [per_question_metrics(run) for run in runs]
    questions = [
        QuestionMetrics(
            number=same[0].number,
            exploratory_queries=sum(m.exploratory_queries for m in same) / len(same),
            first_step_seconds=sum(m.first_step_seconds for m in same) / len(same),
        )
        for same in zip(*per_run, strict=True)
    ]
    return LogSummary(
        run_count=len(runs),
        questions=questions,
        exploratory_queries_per_question=sum(q.exploratory_queries for q in questions)
        / len(questions),
        block_means=block_means(questions),
        first_step_growth=first_step_growth(questions),
        fitted_change=fitted_change(questions),
    )


def analyse_log(path: Path) -> LogSummary:
    return summarise(load_runs(path))


# ---- our own Run artifacts (docs/run-artifacts.md) ---------------------------------------

BLOCKS = ((1, 10), (11, 20), (21, 30), (31, 40))


@dataclass(frozen=True)
class ArtifactQuestion:
    number: int
    first_step_seconds: float
    first_step_memory_seconds: float
    exploratory_queries: int


@dataclass(frozen=True)
class RunArtifact:
    memory_setup: str
    model_alias: str
    seed: int
    status: str
    score: float | None
    questions: list[ArtifactQuestion]


def load_run_artifact(path: Path) -> RunArtifact:
    data = json.loads(Path(path).read_text())
    if data.get("artifact_type") != "logmem_run" or data.get("format_version") != 1:
        raise ValueError(f"{path}: not a logmem run artifact (format_version 1)")
    return RunArtifact(
        memory_setup=data["memory_setup"],
        model_alias=data["model_alias"],
        seed=data["seed"],
        status=data["status"],
        score=data.get("score"),
        questions=[
            ArtifactQuestion(
                q["number"],
                q["first_step_seconds"],
                q["first_step_memory_seconds"],
                q["exploratory_queries"],
            )
            for q in data["questions"]
        ],
    )


def find_artifacts(paths: list[Path]) -> list[Path]:
    """Artifact files named directly, or found as *.json inside the named directories."""
    found: list[Path] = []
    for path in paths:
        found.extend(sorted(path.glob("*.json")) if path.is_dir() else [path])
    return found


@dataclass(frozen=True)
class BlockMemory:
    label: str
    first_step_seconds: float
    memory_seconds: float

    @property
    def memory_share(self) -> float:
        return self.memory_seconds / self.first_step_seconds if self.first_step_seconds else 0.0


@dataclass(frozen=True)
class ArtifactSummary:
    run_count: int
    incomplete_runs: int
    score_mean: float | None
    score_min: float | None
    score_max: float | None
    exploratory_queries_per_question: float
    blocks: list[BlockMemory]


def summarise_artifacts(runs: list[RunArtifact]) -> ArtifactSummary:
    """Pool Runs by position: mean First-Step Time and Memory Time within each block of
    Questions, and Memory Time as a share of First-Step Time."""
    blocks = []
    for low, high in BLOCKS:
        selected = [q for r in runs for q in r.questions if low <= q.number <= high]
        n = len(selected) or 1
        blocks.append(
            BlockMemory(
                f"{low}-{high}",
                sum(q.first_step_seconds for q in selected) / n,
                sum(q.first_step_memory_seconds for q in selected) / n,
            )
        )
    scores = [r.score for r in runs if r.score is not None]
    every = [q for r in runs for q in r.questions]
    return ArtifactSummary(
        run_count=len(runs),
        incomplete_runs=sum(1 for r in runs if r.status != "complete"),
        score_mean=sum(scores) / len(scores) if scores else None,
        score_min=min(scores) if scores else None,
        score_max=max(scores) if scores else None,
        exploratory_queries_per_question=(
            sum(q.exploratory_queries for q in every) / len(every) if every else 0.0
        ),
        blocks=blocks,
    )
