"""Results tables and the headline chart, on small hand-made artifacts with known answers."""

import json

from logmem_study.analysis import find_artifacts, load_run_artifact
from logmem_study.cli import main
from logmem_study.results import first_step_curves, result_rows


def write(path, setup="raw-log", model="luna", seed=0, score=0.5, status="complete",
          first=lambda n: 2.0, explore=lambda n: 2, correct=lambda n: True,
          memory=lambda n: 1.0, session=0.10, background=0.0,
          stale=lambda n: None):  # fmt: skip
    qs = [
        {
            "number": n,
            "first_step_seconds": first(n),
            "first_step_memory_seconds": 0.0,
            "memory_seconds": memory(n),
            "exploratory_queries": explore(n),
            "correct": correct(n),
            **({"stale_facts": stale(n)} if stale(n) is not None else {}),
        }
        for n in range(1, 41)
    ]
    path.write_text(
        json.dumps(
            {
                "artifact_type": "logmem_run",
                "format_version": 1,
                "benchmark": "database_exploration",
                "memory_setup": setup,
                "model_alias": model,
                "seed": seed,
                "status": status,
                "score": score,
                "cost_usd": {"session": session, "background": background},
                "questions": qs,
            }
        )  # fmt: skip
    )


def rows(tmp_path):
    return result_rows([load_run_artifact(p) for p in find_artifacts([tmp_path])])


def test_row_per_setup_and_model_with_mean_and_run_to_run_spread(tmp_path):
    write(tmp_path / "a.json", seed=0, score=0.4, session=0.10, background=0.02)
    write(tmp_path / "b.json", seed=1, score=0.6, session=0.30, background=0.04)
    write(tmp_path / "c.json", setup="no-memory", score=0.2)
    write(tmp_path / "d.json", model="sol", score=0.9)
    by_key = {(r.memory_setup, r.model_alias): r for r in rows(tmp_path)}
    assert set(by_key) == {("raw-log", "luna"), ("no-memory", "luna"), ("raw-log", "sol")}
    r = by_key[("raw-log", "luna")]
    assert r.runs == 2
    assert r.score.mean == 0.5 and abs(r.score.sd - 0.1414213) < 1e-6  # sample sd of 0.4, 0.6
    assert abs(r.cost_session.mean - 0.20) < 1e-12 and abs(r.cost_background.mean - 0.03) < 1e-12
    assert by_key[("no-memory", "luna")].score.sd is None  # one Run: no spread


def test_first_step_time_by_half_exploratory_queries_and_memory_time(tmp_path):
    write(tmp_path / "a.json", first=lambda n: 10.0 if n <= 20 else 30.0,
          explore=lambda n: 1 if n % 2 else 3, memory=lambda n: 4.0)  # fmt: skip
    (r,) = rows(tmp_path)
    assert r.first_step_first_half.mean == 10.0 and r.first_step_second_half.mean == 30.0
    assert r.exploratory_queries.mean == 2.0
    assert r.memory_time.mean == 4.0


def test_stale_fact_errors_are_wrong_answers_without_checking_after_the_change(tmp_path):
    # Q21-25 wrong without a query (3 stale), Q26 wrong after exploring, Q5 wrong before change.
    wrong = {21, 22, 23, 26, 5}
    write(tmp_path / "a.json", correct=lambda n: n not in wrong,
          explore=lambda n: 1 if n in (26, 5) else 0)  # fmt: skip
    (r,) = rows(tmp_path)
    assert r.stale_fact_errors.mean == 3.0


def test_stale_fact_errors_use_the_recorded_served_stale_facts_when_present(tmp_path):
    # Q21 wrong after a stale Fact was served; Q22 wrong with none served (a guess, not stale);
    # Q23 right despite a stale Fact; the old proxy would count Q21, Q22 (no queries).
    wrong = {21, 22}
    served = {21: [1], 23: [1]}
    write(tmp_path / "a.json", correct=lambda n: n not in wrong, explore=lambda n: 0,
          stale=lambda n: {"served_stale": served.get(n, []), "suspect": []})  # fmt: skip
    (r,) = rows(tmp_path)
    assert r.stale_fact_errors.mean == 1.0


def test_aborted_runs_are_counted_but_not_averaged(tmp_path):
    write(tmp_path / "a.json", score=0.6)
    write(tmp_path / "b.json", seed=1, score=0.0, status="aborted_spend_limit")
    (r,) = rows(tmp_path)
    assert (r.runs, r.aborted, r.score.mean) == (1, 1, 0.6)


def test_curves_average_runs_by_position_per_setup(tmp_path):
    write(tmp_path / "a.json", first=lambda n: float(n))
    write(tmp_path / "b.json", seed=1, first=lambda n: n + 2.0)
    write(tmp_path / "c.json", setup="no-memory", first=lambda n: 1.0)
    write(tmp_path / "d.json", model="sol", first=lambda n: 99.0)
    curves = first_step_curves([load_run_artifact(p) for p in find_artifacts([tmp_path])], "luna")
    assert set(curves) == {"raw-log", "no-memory"}
    assert curves["raw-log"][7].mean == 8.0 and len(curves["raw-log"]) == 40


def test_cli_prints_table_and_writes_chart(tmp_path, capsys):
    write(tmp_path / "a.json", score=0.4)
    write(tmp_path / "b.json", seed=1, score=0.6)
    chart = tmp_path / "chart.png"
    main(["--artifacts", str(tmp_path), "--results", "--chart", str(chart)])
    out = capsys.readouterr().out
    assert "| database_exploration | raw-log | luna | 2 | 0.500 ± 0.141 |" in out
    assert chart.read_bytes()[:4] == b"\x89PNG"
