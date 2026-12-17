"""Analysis tracer: published CL-bench logs to per-Question metrics."""

import gzip
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

_HEADER = re.compile(r"Question (\d+)/\d+")  # CL-bench: /40; BIRD: the database's count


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
    """One Question of a Run artifact. Fields that need per-model-turn latency are None when
    the artifact cannot supply them.

    Memory overhead = latency of the model turns whose output was a memory tool call + the
    memory tool execution time ("tool execution time").
    """

    number: int
    first_step_seconds: float
    first_step_tool_seconds: float
    exploratory_queries: int
    memory_calls: int | None = None  # all steps
    turns_before_first_action: int | None = None
    first_step_overhead_seconds: float | None = None
    overhead_seconds: float | None = None  # all steps
    tool_seconds: float | None = None  # all steps
    derived: bool = False  # turns recovered from model_calls, not recorded directly
    memory_seconds: float | None = None  # Memory Time over all steps
    correct: bool | None = None  # from the task result; None on aborted Runs
    # {suspect, dropped, served_stale}: Fact ids; None in artifacts written before it existed
    # and for Memory Setups without Facts
    stale_facts: dict[str, list[int]] | None = None


@dataclass(frozen=True)
class RunArtifact:
    memory_setup: str
    model_alias: str
    seed: int
    status: str
    score: float | None
    questions: list[ArtifactQuestion]
    benchmark: str = "database_exploration"
    cost_usd: dict[str, float] = field(default_factory=dict)  # {session, background}

    @property
    def setup_label(self) -> str:
        return f"{self.memory_setup}/{self.model_alias}"


_MATCH_TOLERANCE = 0.05  # seconds: clock ticks between a step's start and its first model call


def _recorded_turns(step: dict) -> list[dict] | None:
    return step.get("turns")


def _derive_turns(steps: list[dict], model_seconds: list[float]) -> list[list[dict]] | None:
    """Older artifacts have no per-turn record. Model turns arrive in order, so each step owns
    the shortest run of them whose latency plus the step's tool execution time equals the
    step's latency; the last of them issued the action, and the others were memory turns (or
    nudges, when the step made no memory call). None if any step cannot be matched or its turns
    are ambiguous."""
    turns: list[list[dict]] = []
    used = 0
    for step in steps:
        total = step["memory_seconds"]
        taken: list[float] = []
        while abs(total - step["latency_seconds"]) > _MATCH_TOLERANCE:
            if used + len(taken) >= len(model_seconds) or total > step["latency_seconds"]:
                return None
            taken.append(model_seconds[used + len(taken)])
            total += taken[-1]
        if not taken:
            return None
        used += len(taken)
        extra = len(taken) - 1  # turns before the action turn
        if extra > step["memory_calls"] > 0:
            return None  # some of them were nudges, but which cannot be told: do not guess
        kind = "memory" if step["memory_calls"] else "nudge"
        turns.append(
            [{"kind": kind, "seconds": t} for t in taken[:-1]]
            + [{"kind": "action", "seconds": taken[-1]}]
        )
    return turns


def _question(q: dict, session_seconds: list[float]) -> ArtifactQuestion:
    base = ArtifactQuestion(
        q["number"],
        q["first_step_seconds"],
        q["first_step_memory_seconds"],
        q["exploratory_queries"],
        memory_seconds=q.get("memory_seconds"),
        correct=q.get("correct"),
        stale_facts=q.get("stale_facts"),
    )
    steps = q.get("steps")
    if not steps:
        return base
    memory_calls = sum(s["memory_calls"] for s in steps)
    tool = sum(s["memory_seconds"] for s in steps)
    derived = _recorded_turns(steps[0]) is None
    if derived:
        step_turns = _derive_turns(steps, session_seconds)
        if step_turns is None:
            return replace(base, memory_calls=memory_calls, tool_seconds=tool)
    else:
        step_turns = [_recorded_turns(s) or [] for s in steps]

    def overhead(step: dict, turns: list[dict]) -> float:
        return step["memory_seconds"] + sum(t["seconds"] for t in turns if t["kind"] == "memory")

    overheads = [overhead(s, t) for s, t in zip(steps, step_turns, strict=True)]
    return replace(
        base,
        memory_calls=memory_calls,
        turns_before_first_action=sum(1 for t in step_turns[0] if t["kind"] != "action"),
        first_step_overhead_seconds=overheads[0],
        overhead_seconds=sum(overheads),
        tool_seconds=tool,
        derived=derived,
    )


def load_run_artifact(path: Path) -> RunArtifact:
    data = json.loads(Path(path).read_text())
    if data.get("artifact_type") != "logmem_run" or data.get("format_version") != 1:
        raise ValueError(f"{path}: not a logmem run artifact (format_version 1)")
    calls = data.get("model_calls", [])
    return RunArtifact(
        memory_setup=data["memory_setup"],
        model_alias=data["model_alias"],
        seed=data["seed"],
        status=data["status"],
        score=data.get("score"),
        benchmark=data.get("benchmark", "database_exploration"),
        cost_usd=dict(data.get("cost_usd", {})),
        questions=[
            _question(
                q,
                [
                    c["seconds"]
                    for c in calls
                    if c["question"] == q["number"] and c["phase"] == "session"
                ],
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


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


@dataclass(frozen=True)
class BlockMemory:
    """Means over the Questions of one block, pooled over Runs. Memory metrics are None when no
    Question of the block has per-turn data."""

    label: str
    questions: int
    first_step_seconds: float
    tool_seconds: float  # first step only: memory tool execution time
    memory_calls: float | None  # per Question, all steps
    turns_before_first_action: float | None
    memory_overhead_seconds: float | None  # first step only
    question_overhead_seconds: float | None  # all steps
    overhead_questions: int  # Questions with per-turn data
    overhead_first_step_seconds: float | None  # First-Step Time of those same Questions

    @property
    def memory_share(self) -> float | None:
        """Memory overhead (first step) as a share of First-Step Time."""
        if self.memory_overhead_seconds is None or not self.overhead_first_step_seconds:
            return None
        return self.memory_overhead_seconds / self.overhead_first_step_seconds


@dataclass(frozen=True)
class ArtifactSummary:
    label: str
    run_count: int
    incomplete_runs: int
    score_mean: float | None
    score_min: float | None
    score_max: float | None
    exploratory_queries_per_question: float
    derived_questions: int
    blocks: list[BlockMemory]


def summarise_artifacts(runs: list[RunArtifact]) -> ArtifactSummary:
    """Pool Runs by position: per block of Questions, mean First-Step Time, memory calls, model
    turns before the first action, memory overhead and its share of First-Step Time."""
    blocks = []
    for low, high in BLOCKS:
        selected = [q for r in runs for q in r.questions if low <= q.number <= high]
        timed = [q for q in selected if q.first_step_overhead_seconds is not None]
        counted = [q for q in selected if q.memory_calls is not None]
        whole = [q for q in selected if q.overhead_seconds is not None]
        blocks.append(
            BlockMemory(
                f"{low}-{high}",
                len(selected),
                _mean([q.first_step_seconds for q in selected]) or 0.0,
                _mean([q.first_step_tool_seconds for q in selected]) or 0.0,
                _mean([q.memory_calls for q in counted]),
                _mean([q.turns_before_first_action for q in timed]),
                _mean([q.first_step_overhead_seconds for q in timed]),
                _mean([q.overhead_seconds for q in whole]),
                len(timed),
                _mean([q.first_step_seconds for q in timed]),
            )
        )
    scores = [r.score for r in runs if r.score is not None]
    every = [q for r in runs for q in r.questions]
    return ArtifactSummary(
        label=runs[0].setup_label if runs else "",
        run_count=len(runs),
        incomplete_runs=sum(1 for r in runs if r.status != "complete"),
        score_mean=sum(scores) / len(scores) if scores else None,
        score_min=min(scores) if scores else None,
        score_max=max(scores) if scores else None,
        exploratory_queries_per_question=(
            sum(q.exploratory_queries for q in every) / len(every) if every else 0.0
        ),
        derived_questions=sum(1 for q in every if q.derived and q.overhead_seconds is not None),
        blocks=blocks,
    )


def summarise_by_setup(runs: list[RunArtifact]) -> list[ArtifactSummary]:
    """One summary per Memory Setup and model, in order of first appearance."""
    groups: dict[str, list[RunArtifact]] = {}
    for run in runs:
        groups.setdefault(run.setup_label, []).append(run)
    return [summarise_artifacts(group) for group in groups.values()]
