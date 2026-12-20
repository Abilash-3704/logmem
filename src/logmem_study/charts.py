"""Write-up charts (PNG + data CSV) regenerated from run artifacts by `logmem-analyze --charts`.

a) accuracy before (Q1-20) vs after (Q21-40) the schema change per setup, one chart per model;
b) First-Step Time over Questions 1-40 per setup, for one model;
c) accuracy against mean First-Step Time, one dot per setup, for one model.
Colour follows the Memory Setup by name (Okabe-Ito, fixed order), never its rank in a chart.
"""

import csv
import statistics as st
from pathlib import Path

ORDER = [
    "no-memory",
    "icl",
    "raw-log",
    "fact-sheet",
    "fact-sheet-750",
    "fact-sheet-3000",
    "logmem",
    "logmem-v2",
]
COLORS = dict(
    zip(
        ORDER,
        ["#6E6E6E", "#E69F00", "#0072B2", "#009E73", "#56B4E9", "#F0E442", "#CC79A7", "#D55E00"],
        strict=True,
    )
)
INK, MUTED, GRID = "#1f2328", "#6a737d", "#e5e7eb"


def _by_model_setup(artifacts: list[dict]) -> dict[str, dict[str, list[dict]]]:
    out: dict[str, dict[str, list[dict]]] = {}
    for a in sorted(artifacts, key=lambda a: a["seed"]):
        if a.get("benchmark") == "database_exploration" and a.get("status") == "complete":
            out.setdefault(a["model_alias"], {}).setdefault(a["memory_setup"], []).append(a)
    return {
        m: {s: g[s] for s in sorted(g, key=lambda s: ORDER.index(s) if s in ORDER else 99)}
        for m, g in out.items()
    }


def _acc(run: dict, lo: int, hi: int) -> float:
    qs = [q for q in run["questions"] if lo <= q["number"] <= hi]
    return sum(bool(q["correct"]) for q in qs) / len(qs)


def _color(setup: str) -> str:
    return COLORS.get(setup, "#000000")


def _csv(path: Path, header: list[str], rows: list[list]) -> Path:
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def _axes(title: str, xlabel: str, ylabel: str, size=(9, 5)):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=size, dpi=150)
    ax.set_title(title, color=INK, fontsize=11, loc="left")
    ax.set_xlabel(xlabel, color=INK)
    ax.set_ylabel(ylabel, color=INK)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=MUTED)
    return fig, ax, plt


def accuracy_before_after(setups: dict[str, list[dict]], model: str, out: Path) -> list[Path]:
    names = sorted(setups, key=lambda n: n != "raw-log")  # the control first, rest in order
    rows = []
    fig, ax, plt = _axes(
        f"{model.title()}: accuracy before vs after the schema change", "", "Accuracy"
    )
    for i, name in enumerate(names):
        color = _color(name)
        for run in setups[name]:
            b, a = _acc(run, 1, 20), _acc(run, 21, 40)
            rows.append([model, name, run["seed"], round(b, 4), round(a, 4), round(b - a, 4)])
            ax.scatter([i - 0.15], [b], s=14, color=color, alpha=0.45, zorder=2)
            ax.scatter([i + 0.15], [a], s=14, color=color, alpha=0.45, zorder=2, marker="s")
        low = min(min(_acc(r, 1, 20), _acc(r, 21, 40)) for r in setups[name])
        mb = st.mean(_acc(r, 1, 20) for r in setups[name])
        ma = st.mean(_acc(r, 21, 40) for r in setups[name])
        ax.plot([i - 0.15, i + 0.15], [mb, ma], color=color, linewidth=2, zorder=3)
        ax.scatter([i - 0.15], [mb], s=70, color=color, edgecolor="white", linewidth=1.5, zorder=4)
        ax.scatter([i + 0.15], [ma], s=70, color=color, edgecolor="white", linewidth=1.5, zorder=4,
                   marker="s")  # fmt: skip
        ax.annotate(f"{mb - ma:+.2f}".replace("+", "−"), (i, low - 0.06), ha="center",
                    fontsize=8, color=MUTED)  # fmt: skip
    labels = ["raw-log (control)" if n == "raw-log" else n for n in names]
    ax.set_xticks(range(len(names)), labels, rotation=20, ha="right", color=INK)
    ax.set_ylim(0, 1)
    ax.text(0.01, 0.02, ("circle: Q1-20   square: Q21-40   large = mean, small = one seed   "
         "number: drop in mean accuracy"),
            transform=ax.transAxes, fontsize=8, color=MUTED)  # fmt: skip
    fig.tight_layout()
    png = out / f"accuracy-before-after-{model}.png"
    fig.savefig(png)
    plt.close(fig)
    data = _csv(
        out / f"accuracy-before-after-{model}.csv",
        ["model", "setup", "seed", "accuracy_q1_20", "accuracy_q21_40", "drop"],
        rows,
    )
    return [png, data]


def _rolling(values: list[float], window: int) -> list[float]:
    """Centred rolling mean; the window shrinks at the ends."""
    half = window // 2
    return [st.mean(values[max(0, i - half) : i + half + 1]) for i in range(len(values))]


def first_step_over_questions(
    setups: dict[str, list[dict]], model: str, out: Path, smooth: int = 0
) -> list[Path]:
    note = f"{smooth}-question rolling mean" if smooth else "mean"
    fig, ax, plt = _axes(
        f"{model.title()}: first-step time by Question ({note}, band = ±1 sd across seeds)",
        "Question (position in the Run)",
        "First-step time (s)",
    )
    rows, ends = [], []
    for name, runs in setups.items():
        xs = list(range(1, 41))
        series = [
            [q["first_step_seconds"] for r in runs for q in r["questions"] if q["number"] == n]
            for n in xs
        ]
        mean = [st.mean(v) for v in series]
        sd = [st.stdev(v) if len(v) > 1 else 0.0 for v in series]
        if smooth:
            mean, sd = _rolling(mean, smooth), _rolling(sd, smooth)
        for n, m, s, v in zip(xs, mean, sd, series, strict=True):
            rows.append([model, name, n, round(m, 4), round(s, 4), len(v)])
        ax.plot(xs, mean, color=_color(name), linewidth=2, label=name)
        ax.fill_between(xs, [m - s for m, s in zip(mean, sd, strict=True)],
                        [m + s for m, s in zip(mean, sd, strict=True)],
                        color=_color(name), alpha=0.15, linewidth=0)  # fmt: skip
        ends.append((mean[-1], name))
    ymax = ax.get_ylim()[1]
    gap, last_y = 0.045 * ymax, -1e9
    for y, name in sorted(ends):  # direct labels at the right edge, nudged apart
        y_text = max(y, last_y + gap)
        ax.annotate(name, (40, y), xytext=(41, y_text), textcoords="data", fontsize=9, color=INK,
                    va="center", annotation_clip=False,
                    arrowprops={"arrowstyle": "-", "color": MUTED, "linewidth": 0.6})  # fmt: skip
        last_y = y_text
    ax.axvline(20.5, color=MUTED, linestyle="--", linewidth=1)
    ax.text(20.7, ymax, "schema change", color=MUTED, fontsize=9, va="top")
    ax.set_xlim(1, 40)
    ax.set_ylim(0, ymax)
    fig.tight_layout(rect=(0, 0, 0.9, 1))
    suffix = "-smoothed" if smooth else ""
    png = out / f"first-step-time-{model}{suffix}.png"
    fig.savefig(png)
    plt.close(fig)
    data = _csv(
        out / f"first-step-time-{model}{suffix}.csv",
        ["model", "setup", "question", "mean_seconds", "sd_seconds", "n"],
        rows,
    )
    return [png, data]


def accuracy_vs_first_step(setups: dict[str, list[dict]], model: str, out: Path) -> list[Path]:
    fig, ax, plt = _axes(
        f"Accuracy against mean first-step time, model {model} (one dot per setup; bars = ±1 sd)",
        "Mean first-step time over Questions 1-40 (s)",
        "Accuracy",
    )
    rows, placed = [], []
    for name, runs in setups.items():
        times = [st.mean(q["first_step_seconds"] for q in r["questions"]) for r in runs]
        accs = [r["accuracy"] for r in runs]
        t, a = st.mean(times), st.mean(accs)
        ts = st.stdev(times) if len(times) > 1 else 0.0
        asd = st.stdev(accs) if len(accs) > 1 else 0.0
        rows.append([model, name, len(runs), round(t, 4), round(ts, 4), round(a, 4), round(asd, 4)])
        ax.errorbar([t], [a], xerr=[ts], yerr=[asd], color=_color(name), alpha=0.5, linewidth=1)
        ax.scatter([t], [a], s=80, color=_color(name), edgecolor="white", linewidth=1.5, zorder=3)
        near = any(abs(t - t2) < 0.8 and abs(a - a2) < 0.03 for t2, a2 in placed)
        placed.append((t, a))
        ax.annotate(name, (t, a), xytext=(8, -14 if near else 6), textcoords="offset points",
                    fontsize=9, color=INK)  # fmt: skip
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_xlim(left=0)
    ax.text(0.99, 0.02, "up and to the left is better", transform=ax.transAxes, ha="right",
            fontsize=9, color=MUTED, style="italic")  # fmt: skip
    fig.tight_layout()
    png = out / f"accuracy-vs-first-step-{model}.png"
    fig.savefig(png)
    plt.close(fig)
    data = _csv(
        out / f"accuracy-vs-first-step-{model}.csv",
        [
            "model",
            "setup",
            "runs",
            "mean_first_step_s",
            "sd_first_step_s",
            "accuracy",
            "sd_accuracy",
        ],
        rows,
    )
    return [png, data]


def write_charts(artifacts: list[dict], out: Path, model: str) -> list[Path]:
    """a) for every model in the artifacts; b) and c) for `model`. Returns the files written."""
    out.mkdir(parents=True, exist_ok=True)
    grouped = _by_model_setup(artifacts)
    if model not in grouped:
        raise ValueError(f"no complete database_exploration Runs for model '{model}'")
    paths: list[Path] = []
    for m, setups in grouped.items():
        paths += accuracy_before_after(setups, m, out)
    paths += first_step_over_questions(grouped[model], model, out)
    paths += first_step_over_questions(grouped[model], model, out, smooth=5)
    paths += accuracy_vs_first_step(grouped[model], model, out)
    return paths
