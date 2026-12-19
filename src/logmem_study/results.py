"""Results tables and the headline chart, from Run artifacts.

One row per Benchmark, Memory Setup and model, over the complete Runs. Spread is the sample
standard deviation across Runs (shown only with two or more Runs). Aborted Runs are left out.

Stale Fact errors after the Schema Change: Questions 21-40 answered wrongly after the agent was
served a Fact that the Question's Background Step found stale (recorded per Question as
`stale_facts.served_stale`; see docs/run-artifacts.md). Artifacts without that record (older
Runs, and setups with no Facts) fall back to a behavioural proxy: a wrong answer without a single
Exploratory Query, that is, answered from memory without checking the changed database. The proxy
also counts a wrong answer that came from a plain guess, so it is an upper bound.
"""

import statistics
from dataclasses import dataclass
from pathlib import Path

from logmem_study.analysis import RunArtifact

HALVES = ((1, 20), (21, 40))


@dataclass(frozen=True)
class Stat:
    mean: float | None
    sd: float | None  # None with fewer than two values
    n: int

    def format(self, spec: str = ".2f") -> str:
        if self.mean is None:
            return "n/a"
        text = format(self.mean, spec)
        return text if self.sd is None else f"{text} ± {format(self.sd, spec)}"


def stat(values: list[float]) -> Stat:
    if not values:
        return Stat(None, None, 0)
    sd = statistics.stdev(values) if len(values) > 1 else None
    return Stat(statistics.fmean(values), sd, len(values))


@dataclass(frozen=True)
class ResultRow:
    benchmark: str
    memory_setup: str
    model_alias: str
    runs: int
    aborted: int
    score: Stat
    exploratory_queries: Stat  # per Question
    first_step_first_half: Stat  # seconds, Questions 1-20
    first_step_second_half: Stat  # seconds, Questions 21-40
    memory_time: Stat  # seconds per Question
    cost_session: Stat  # USD per Run
    cost_background: Stat
    stale_fact_errors: Stat  # per Run, Questions 21-40


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _per_run(runs: list[RunArtifact], fn) -> Stat:
    values = [v for r in runs if (v := fn(r)) is not None]
    return stat(values)


def _half(run: RunArtifact, low: int, high: int) -> float | None:
    return _mean([q.first_step_seconds for q in run.questions if low <= q.number <= high])


def _stale_errors(run: RunArtifact) -> float | None:
    after = [q for q in run.questions if q.number >= 21]
    if any(q.correct is None for q in after):
        return None
    if after and all(q.stale_facts is not None for q in after):
        return float(sum(1 for q in after if not q.correct and q.stale_facts["served_stale"]))
    return float(sum(1 for q in after if not q.correct and q.exploratory_queries == 0))


def result_rows(runs: list[RunArtifact]) -> list[ResultRow]:
    groups: dict[tuple[str, str, str], list[RunArtifact]] = {}
    for run in runs:
        groups.setdefault((run.benchmark, run.memory_setup, run.model_alias), []).append(run)
    rows = []
    for (benchmark, setup, model), group in sorted(groups.items()):
        done = [r for r in group if r.status == "complete"]
        rows.append(
            ResultRow(
                benchmark,
                setup,
                model,
                len(done),
                len(group) - len(done),
                _per_run(done, lambda r: r.score),
                _per_run(done, lambda r: _mean([q.exploratory_queries for q in r.questions])),
                _per_run(done, lambda r: _half(r, *HALVES[0])),
                _per_run(done, lambda r: _half(r, *HALVES[1])),
                _per_run(
                    done,
                    lambda r: _mean(
                        [q.memory_seconds for q in r.questions if q.memory_seconds is not None]
                    ),
                ),
                _per_run(done, lambda r: r.cost_usd.get("session")),
                _per_run(done, lambda r: r.cost_usd.get("background")),
                _per_run(done, _stale_errors),
            )
        )
    return rows


COLUMNS = (
    ("Benchmark", lambda r: r.benchmark),
    ("Memory Setup", lambda r: r.memory_setup),
    ("Model", lambda r: r.model_alias),
    ("Runs", lambda r: str(r.runs) + (f" (+{r.aborted} aborted)" if r.aborted else "")),
    ("Score", lambda r: r.score.format(".3f")),
    ("Exploratory Queries / Question", lambda r: r.exploratory_queries.format(".2f")),
    ("First-Step Time Q1-20 (s)", lambda r: r.first_step_first_half.format(".2f")),
    ("First-Step Time Q21-40 (s)", lambda r: r.first_step_second_half.format(".2f")),
    ("Memory Time / Question (s)", lambda r: r.memory_time.format(".2f")),
    ("Cost, Session ($/Run)", lambda r: r.cost_session.format(".4f")),
    ("Cost, Background ($/Run)", lambda r: r.cost_background.format(".4f")),
    ("Stale Fact errors Q21-40", lambda r: r.stale_fact_errors.format(".2f")),
)


def format_results_table(rows: list[ResultRow]) -> str:
    """Markdown table; each cell is mean ± run-to-run standard deviation."""
    header = [name for name, _ in COLUMNS]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(get(r) for _, get in COLUMNS) + " |" for r in rows]
    return "\n".join(lines)


# ---- headline chart ------------------------------------------------------------------------

# Okabe-Ito, a colorblind-safe categorical set, assigned in fixed order by Memory Setup name.
SETUP_ORDER = ["no-memory", "icl", "raw-log", "fact-sheet", "logmem", "logmem-v2"]
PALETTE = ["#6E6E6E", "#E69F00", "#0072B2", "#009E73", "#CC79A7", "#D55E00", "#56B4E9", "#000000"]


def setup_color(setup: str, known: list[str]) -> str:
    order = [s for s in SETUP_ORDER if s in known] + sorted(set(known) - set(SETUP_ORDER))
    return PALETTE[order.index(setup) % len(PALETTE)]


def first_step_curves(runs: list[RunArtifact], model: str) -> dict[str, dict[int, Stat]]:
    """Per Memory Setup, First-Step Time at each position 1-40 over the complete Runs."""
    by_setup: dict[str, dict[int, list[float]]] = {}
    for run in runs:
        if run.model_alias != model or run.status != "complete":
            continue
        positions = by_setup.setdefault(run.memory_setup, {})
        for q in run.questions:
            positions.setdefault(q.number, []).append(q.first_step_seconds)
    return {s: {n: stat(v) for n, v in sorted(p.items())} for s, p in sorted(by_setup.items())}


def plot_first_step_time(runs: list[RunArtifact], model: str, path: Path) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    curves = first_step_curves(runs, model)
    if not curves:
        raise ValueError(f"no complete Runs for model '{model}'")
    ink, muted = "#1f2328", "#6a737d"
    fig, ax = plt.subplots(figsize=(9, 5), dpi=150)
    for setup, points in curves.items():
        color = setup_color(setup, list(curves))
        xs = list(points)
        ys = [points[x].mean for x in xs]
        ax.plot(xs, ys, color=color, linewidth=2, label=setup)
        spread = [points[x].sd or 0.0 for x in xs]
        lower = [y - s for y, s in zip(ys, spread, strict=True)]
        upper = [y + s for y, s in zip(ys, spread, strict=True)]
        ax.fill_between(xs, lower, upper, color=color, alpha=0.15, linewidth=0)
        ax.annotate(setup, (xs[-1], ys[-1]), xytext=(6, 0), textcoords="offset points",
                    color=ink, fontsize=9, va="center")  # fmt: skip
    ax.axvline(20.5, color=muted, linestyle="--", linewidth=1)
    ax.text(20.7, ax.get_ylim()[1], "Schema Change", color=muted, fontsize=9, va="top")
    ax.set_xlim(1, 40)
    ax.set_ylim(bottom=0)
    ax.set_xlabel("Question (position in the Run)", color=ink)
    ax.set_ylabel("First-Step Time (s)", color=ink)
    ax.set_title(f"First-Step Time by Question, model {model} (mean, band = ±1 sd across Runs)",
                 color=ink, fontsize=11, loc="left")  # fmt: skip
    ax.grid(axis="y", color="#e5e7eb", linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=muted)
    ax.legend(frameon=False, loc="upper left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path
