"""Charts and the before/after drop analysis regenerate from artifacts ($0)."""

import csv

from logmem_study.charts import write_charts
from logmem_study.report import format_drops


def _run(setup, seed, model, *, early, late):
    questions = [
        {
            "number": n,
            "first_step_seconds": 1.0 + n / 40,
            "correct": (n <= 20) == (n % 20 < early if n <= 20 else n % 20 < late),
        }
        for n in range(1, 41)
    ]
    first = sum(q["correct"] for q in questions[:20]) / 20
    second = sum(q["correct"] for q in questions[20:]) / 20
    return {
        "benchmark": "database_exploration",
        "memory_setup": setup,
        "model_alias": model,
        "seed": seed,
        "status": "complete",
        "accuracy": (first + second) / 2,
        "questions": questions,
    }


def _artifacts():
    out = []
    for seed in range(3):
        out.append(_run("raw-log", seed, "terra", early=15, late=15))
        out.append(_run("fact-sheet", seed, "terra", early=16, late=8))
        out.append(_run("raw-log", seed, "luna", early=8, late=7))
    return out


def test_drops_use_raw_log_as_control_and_split_by_model():
    text = format_drops(_artifacts())
    assert "## terra" in text and "## luna" in text
    terra = text.split("## terra")[1].split("## luna")[0]
    assert "fact-sheet" in terra.split("Drop minus raw-log's drop")[1]
    assert "beyond spread" in terra  # +0.4 against a raw-log drop of 0 with no spread


def test_charts_write_png_and_csv_with_per_seed_rows(tmp_path):
    paths = write_charts(_artifacts(), tmp_path, "terra")
    names = {p.name for p in paths}
    assert {
        "accuracy-before-after-terra.png",
        "accuracy-before-after-luna.png",
        "first-step-time-terra.png",
        "accuracy-vs-first-step-terra.png",
    } <= names
    assert all(p.stat().st_size > 0 for p in paths)
    rows = list(csv.DictReader((tmp_path / "accuracy-before-after-terra.csv").open()))
    assert len(rows) == 6  # 2 setups x 3 seeds
    assert not (tmp_path / "first-step-time-luna.png").exists()  # b and c only for the chosen model
