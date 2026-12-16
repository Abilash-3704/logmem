"""Score gap: our Run artifacts versus Hatchery's published logs, by block and by Question group.

Our artifacts record each Question's reward by position but not its id or difficulty. We recover
them from the upstream question files: schema-drift order is a pure function of the run index
(`question_order`, a copy of the upstream shuffle), and the published logs carry ids and
difficulty on every instance outcome, so both sides are joined on question id.
"""

import gzip
import json
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

PRE_DRIFT_COUNT = 20
POST_DRIFT_COUNT = 20
TASK_SEED = 42  # the schema_drift variant fixes the task seed


@dataclass(frozen=True)
class QuestionInfo:
    question_id: int
    difficulty: str
    category: str


@dataclass(frozen=True)
class ScoredQuestion:
    """One Question of one Run: its position (1-40), id, difficulty, category and reward."""

    number: int
    info: QuestionInfo
    reward: float


Run = list[ScoredQuestion]


def load_question_infos(data_dir: Path) -> tuple[list[QuestionInfo], list[QuestionInfo]]:
    """(pre-drift, post-drift) questions from upstream `questions.json` and post-drift file."""

    def read(name: str) -> list[QuestionInfo]:
        return [
            QuestionInfo(q["question_id"], q.get("difficulty", "unknown"), q.get("category", "?"))
            for q in json.loads((data_dir / name).read_text())
        ]

    return read("questions.json"), read("questions_post_drift.json")


def question_order(
    pre: list[QuestionInfo], post: list[QuestionInfo], run_index: int
) -> list[QuestionInfo]:
    """The 40 Questions in the order upstream's schema_drift variant serves them."""
    first, second = list(pre[:PRE_DRIFT_COUNT]), list(post[:POST_DRIFT_COUNT])
    offset = run_index * 100_003
    random.Random(TASK_SEED + 410_917 + offset).shuffle(first)
    random.Random(TASK_SEED + 910_357 + offset).shuffle(second)
    return first + second


def our_runs(artifacts: list[dict], pre: list[QuestionInfo], post: list[QuestionInfo]) -> list[Run]:
    """Our artifacts as scored Runs; the seed is the run index."""
    runs = []
    for artifact in artifacts:
        order = question_order(pre, post, artifact["seed"])
        runs.append(
            [
                ScoredQuestion(q["number"], order[q["number"] - 1], q["reward"])
                for q in artifact["questions"]
                if "reward" in q
            ]
        )
    return runs


def published_runs(path: Path, known: dict[int, QuestionInfo] | None = None) -> list[Run]:
    """Runs of a published `database_exploration` log, with ids and difficulty per outcome.

    The log has no category; `known` (question id -> upstream info) supplies it."""
    known = known or {}
    with gzip.open(path, "rt") as f:
        log = json.load(f)
    runs = []
    for trace in log["run_traces"]:
        outcomes = sorted(trace["trace"]["instance_outcomes"], key=lambda o: o["instance_index"])
        runs.append(
            [
                ScoredQuestion(
                    o["instance_index"] + 1,
                    QuestionInfo(
                        int(o["instance_id"]),
                        o["metadata"]["difficulty"],
                        known[int(o["instance_id"])].category
                        if int(o["instance_id"]) in known
                        else "?",
                    ),
                    o["reward"],
                )
                for o in outcomes
            ]
        )
    return runs


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _sd(values: list[float]) -> float | None:
    return statistics.stdev(values) if len(values) > 1 else None


BLOCKS = ((1, 10), (11, 20), (21, 30), (31, 40))


@dataclass(frozen=True)
class Slice:
    """Mean reward of one group of Questions: per Run, pooled, and the spread between Runs."""

    label: str
    per_run: list[float | None]
    pooled: float | None
    run_sd: float | None


def _slice(label: str, runs: list[Run], keep) -> Slice:
    per_run = [_mean([q.reward for q in run if keep(q)]) for run in runs]
    present = [v for v in per_run if v is not None]
    pooled = _mean([q.reward for run in runs for q in run if keep(q)])
    return Slice(label, per_run, pooled, _sd(present))


def slices(runs: list[Run]) -> dict[str, list[Slice]]:
    """Mean reward overall, by block of Questions, by difficulty level and by category."""
    difficulties = sorted({q.info.difficulty for run in runs for q in run})
    categories = sorted({q.info.category for run in runs for q in run})
    return {
        "overall": [_slice("all", runs, lambda q: True)],
        "block": [
            _slice(f"{lo}-{hi}", runs, lambda q, lo=lo, hi=hi: lo <= q.number <= hi)
            for lo, hi in BLOCKS
        ],
        "difficulty": [
            _slice(d, runs, lambda q, d=d: q.info.difficulty == d) for d in difficulties
        ],
        "category": [_slice(c, runs, lambda q, c=c: q.info.category == c) for c in categories],
    }


@dataclass(frozen=True)
class GapRow:
    group: str
    label: str
    ours: Slice
    published: Slice

    @property
    def gap(self) -> float | None:
        if self.ours.pooled is None or self.published.pooled is None:
            return None
        return self.published.pooled - self.ours.pooled


def score_gap(ours: list[Run], published: list[Run]) -> list[GapRow]:
    """Published minus ours, pooled, for every slice either side has."""
    mine, theirs = slices(ours), slices(published)
    rows = []
    for group in mine:
        labels = list(dict.fromkeys(s.label for s in mine[group] + theirs[group]))
        for label in labels:
            empty = Slice(label, [], None, None)
            rows.append(
                GapRow(
                    group,
                    label,
                    next((s for s in mine[group] if s.label == label), empty),
                    next((s for s in theirs[group] if s.label == label), empty),
                )
            )
    return rows


def paired_by_position(ours: list[Run], published: list[Run]) -> list[tuple[int, float, float]]:
    """Per Question position, mean reward ours and published over the run indices both have.

    Same run index means the same Question sequence (checked by `same_sequence`), so these are
    paired comparisons. Returns (position, ours, published) for each position.
    """
    n = min(len(ours), len(published))
    return [
        (
            pos,
            sum(ours[i][pos - 1].reward for i in range(n)) / n,
            sum(published[i][pos - 1].reward for i in range(n)) / n,
        )
        for pos in range(1, len(ours[0]) + 1)
    ]


def same_sequence(ours: list[Run], published: list[Run]) -> bool:
    """True when run i of both sides served the same Question ids in the same order."""
    return all(
        [q.info.question_id for q in a] == [q.info.question_id for q in b]
        for a, b in zip(ours, published, strict=False)
    )


def worst_questions(
    ours: list[Run], published: list[Run], top: int = 8
) -> list[tuple[int, float, float]]:
    """Question ids with the largest (published - ours) mean reward, pooled over Runs."""

    def by_id(runs: list[Run]) -> dict[int, float]:
        grouped: dict[int, list[float]] = {}
        for run in runs:
            for q in run:
                grouped.setdefault(q.info.question_id, []).append(q.reward)
        return {k: sum(v) / len(v) for k, v in grouped.items()}

    a, b = by_id(ours), by_id(published)
    rows = [(qid, a[qid], b[qid]) for qid in a if qid in b]
    return sorted(rows, key=lambda r: r[2] - r[1], reverse=True)[:top]


def format_score_gap(ours: list[Run], published: list[Run]) -> str:
    text = _format_table(ours, published)
    if len(published) > len(ours):
        matched = published[: len(ours)]
        text += (
            f"\n\nSame comparison against only the first {len(ours)} published Run(s) "
            "(same Question sequences as ours):\n" + _format_table(ours, matched, categories=False)
        )
    return text


def _format_table(ours: list[Run], published: list[Run], categories: bool = True) -> str:
    def f(v: float | None) -> str:
        return "n/a" if v is None else f"{v:.3f}"

    def runs_text(s: Slice) -> str:
        return " ".join(f(v) for v in s.per_run)

    lines = [
        f"Ours: {len(ours)} Run(s); published: {len(published)} Run(s). Reward 0-1 per Question.",
        f"Same Question sequence for run indices 0-{min(len(ours), len(published)) - 1}: "
        f"{same_sequence(ours, published)}",
        f"{'group':<10} {'slice':<28} {'ours':>6} {'sd':>6} {'published':>9} {'sd':>6} {'gap':>7}",
    ]
    for row in score_gap(ours, published):
        if row.group == "category" and not categories:
            continue
        lines.append(
            f"{row.group:<10} {row.label:<28} {f(row.ours.pooled):>6} {f(row.ours.run_sd):>6} "
            f"{f(row.published.pooled):>9} {f(row.published.run_sd):>6} {f(row.gap):>7}"
        )
    lines.append("Per-Run scores by slice (ours | published):")
    for group in ("overall", "block", "difficulty"):
        for row in score_gap(ours, published):
            if row.group == group:
                lines.append(
                    f"  {row.group}/{row.label}: {runs_text(row.ours)} | {runs_text(row.published)}"
                )
    lines.append("Questions with the largest gap (id: ours, published):")
    lines += [f"  {qid}: {a:.3f}, {b:.3f}" for qid, a, b in worst_questions(ours, published)]
    return "\n".join(lines)
