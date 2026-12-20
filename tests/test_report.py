"""The CL-bench write-up regenerates from artifacts: tables, ICL SQL gap, spread screen."""

import json

from logmem_study.report import format_report

PRE = [{"question_id": i, "sql": "SELECT 1"} for i in range(1, 21)]
POST = [
    {"question_id": 100 + i, "sql": "SELECT prc_v2 FROM items_g2" if i < 5 else "SELECT 1"}
    for i in range(1, 21)
]


def _run(setup, seed, accuracy, *, sql=True, facts=False):
    questions = []
    for n in range(1, 41):
        steps = [
            {
                "action": "QUERY",
                "memory_calls": 2,
                "sql": "SELECT prc FROM items_g2" if sql else None,
            }
        ]
        if not sql:
            del steps[0]["sql"]
        q = {
            "number": n,
            "first_step_seconds": 1.0,
            "exploratory_queries": 2,
            "steps": steps,
            "correct": n % 2 == 0,
        }
        if facts:
            q["facts_loaded"] = [{"id": 1, "tables": ["items_g2"], "columns": ["prc_usd"]}]
        questions.append(q)
    return {
        "benchmark": "database_exploration",
        "memory_setup": setup,
        "seed": seed,
        "accuracy": accuracy,
        "score": accuracy / 2,
        "cost_usd": {"session": 0.05, "background": 0.01},
        "questions": questions,
    }


def test_report_has_every_table_and_marks_unrecorded_sql(tmp_path):
    (tmp_path / "questions.json").write_text(json.dumps(PRE))
    (tmp_path / "questions_post_drift.json").write_text(json.dumps(POST))
    artifacts = (
        [_run("no-memory", s, 0.30 + 0.01 * s) for s in range(3)]
        + [_run("icl", s, 0.80 + 0.01 * s, sql=False) for s in range(3)]
        + [_run("logmem", s, 0.40, facts=True) for s in range(3)]
    )
    text = format_report(artifacts, tmp_path)
    for heading in (
        "Accuracy and score",
        "Accuracy and score by half",
        "Exploratory queries per Question",
        "First-step time",
        "Memory calls before the first action",
        "(a) Stale-price queries",
        "(b) Questions",
        "Question 103, the only Question a stale price fails",
        "prc_v2 usage after the Schema Change",
        "Cost per Run",
        "Differences larger than",
    ):
        assert heading in text
    assert "icl             not measured" in text
    assert "no-memory vs icl" in text.split("accuracy:")[1].splitlines()[0]
    assert "prc_usd [20, 20, 20]" in text  # logmem: a prc_usd Fact on every post-change Question
    assert "0.310 ± 0.010" in text  # no-memory accuracy mean ± sample sd


def _bird(setup, seed, accuracy, label="bird_exploration/formula_1"):
    run = _run(setup, seed, accuracy)
    run["benchmark"] = label
    run["questions"] = run["questions"][:8]
    return run


def test_bird_report_sections_quarters_and_hint_effect(tmp_path):
    artifacts = [_bird("raw-log", s, 0.30 + 0.01 * s) for s in range(3)] + [
        _bird("raw-log", s, 0.60 + 0.01 * s, "bird_exploration/formula_1-hint") for s in range(3)
    ]
    text = format_report(artifacts, tmp_path)  # no CL-bench artifacts: the questions dir is unused
    assert "# BIRD formula_1 (no hint), 8 Questions" in text
    assert "# BIRD formula_1-hint (WITH the evidence hint), 8 Questions" in text
    assert "Q1-2 | Q3-4 | Q5-6 | Q7-8" in text
    assert "no hint 0.310 ± 0.010 -> hint 0.610 ± 0.010  gap +0.300  (beyond 2 x sd)" in text


def test_halves_and_v2_flips(tmp_path):
    (tmp_path / "questions.json").write_text(json.dumps(PRE))
    (tmp_path / "questions_post_drift.json").write_text(json.dumps(POST))
    lm, v2 = _run("logmem", 0, 0.5), _run("logmem-v2", 0, 0.5)
    v2["questions"][24]["correct"] = not lm["questions"][24]["correct"]  # Q25 differs
    v2["questions"][4]["correct"] = not lm["questions"][4]["correct"]  # Q5: first half, not listed
    v2["fact_diagnostics"] = {
        "schema_checks": [{"question": 21, "facts": [{"fact": 1, "outcome": "annotated"}]}]
    }
    for q in v2["questions"]:
        q["facts_loaded"] = [{"id": 1, "tables": ["items_g2"], "columns": ["prc"]}]
    text = format_report([lm, v2], tmp_path)
    assert "logmem-v2 minus logmem" in text
    assert "Q1-20: accuracy +0.050" in text  # one of 20 flipped in the first half
    assert "Q25 (id " in text and "Q5 (" not in text
    assert "1/1 Facts loaded were annotated" in text
    assert "v2 right and logmem wrong 1, logmem right and v2 wrong 0" in text
