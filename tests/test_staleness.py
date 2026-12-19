from logmem_study.scoregap import QuestionInfo
from logmem_study.staleness import measure, names_stale_price, uses_stale_price

ORDER = [QuestionInfo(n, "hard", "c") for n in range(1, 41)]


def question(n, sqls=(), loaded=()):
    return {
        "number": n,
        "steps": [{"action": "QUERY", "sql": s} for s in sqls] + [{"action": "ANSWER"}],
        "facts_loaded": list(loaded),
    }


PRC_FACT = {"id": 1, "tables": ["items_g2"], "columns": ["prc", "main_cat"]}
OTHER = {"id": 2, "tables": ["items_g1"], "columns": ["prc"]}


def test_stale_price_detection_needs_the_table_and_the_bare_column():
    assert uses_stale_price("SELECT AVG(prc) FROM items_g2")
    assert not uses_stale_price("SELECT AVG(prc_v2) FROM items_g2")
    assert not uses_stale_price("SELECT AVG(prc) FROM items_g1")
    assert names_stale_price(PRC_FACT) and not names_stale_price(OTHER)
    assert names_stale_price({"tables": [], "columns": ["items_g2.prc"]})


def test_measure_counts_stale_queries_and_facts_after_question_21():
    artifact = {
        "memory_setup": "logmem",
        "seed": 0,
        "questions": [
            question(5, ["SELECT prc FROM items_g2"], [PRC_FACT]),  # before Q21: ignored
            question(21, ["SELECT prc FROM items_g2", "SELECT prc_v2 FROM items_g2"], [PRC_FACT]),
            question(22, ["SELECT prc FROM items_g2"], [OTHER]),  # not a prc_v2 Question
        ],
        "fact_diagnostics": {"final_facts": [PRC_FACT, OTHER]},
    }
    row = measure(artifact, ORDER, v2_ids={21})
    assert (row.v2_questions, row.stale_queries, row.stale_query_questions) == (1, 1, 1)
    assert (row.fact_exposures, row.questions_with_fact, row.final_facts) == (1, 1, 1)


def test_artifacts_without_recorded_sql_report_none():
    artifact = {"memory_setup": "raw-log", "seed": 0, "questions": [{"number": 21, "steps": []}]}
    row = measure(artifact, ORDER, v2_ids={21})
    assert row.stale_queries is None and not row.has_facts


def test_the_table_formats_with_and_without_facts():
    from logmem_study.staleness import format_staleness

    artifact = {"memory_setup": "raw-log", "seed": 0, "questions": [{"number": 21, "steps": []}]}
    text = format_staleness([measure(artifact, ORDER, {21})])
    assert "raw-log" in text and "n/a" in text


def test_only_question_103_fails_its_grade_with_a_stale_price():
    """The evaluator accepts a float within max(tolerance, 1%): 101, 105, 114, 118 still pass."""
    import json
    from pathlib import Path

    from logmem_study.staleness import STALE_FAILS_GRADING, STALE_ON_STALE_COLUMN, passes_with_stale

    path = Path("third_party/continual-learning-bench/data/database_exploration")
    questions = {
        q["question_id"]: q for q in json.loads((path / "questions_post_drift.json").read_text())
    }
    failing = {i for i in STALE_ON_STALE_COLUMN if not passes_with_stale(questions[i])}
    assert failing == STALE_FAILS_GRADING == {103}
