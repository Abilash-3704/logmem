"""Seam C for our own Run artifacts: system output -> file -> logmem-analyze."""

import json
from types import SimpleNamespace as NS

import pytest
from harness import make_db, run_question
from test_systems import MODEL, build

from logmem_study.analysis import (
    find_artifacts,
    load_run_artifact,
    summarise_artifacts,
)
from logmem_study.cli import main
from logmem_study.memory import RawLogMemory
from logmem_study.run import artifact_path, merge_task_result


def handmade(path, first_step, memory, score=0.5, status="complete", seed=0):
    questions = [
        {
            "number": n,
            "first_step_seconds": first_step(n),
            "first_step_memory_seconds": memory(n),
            "exploratory_queries": 2,
        }
        for n in range(1, 41)
    ]
    path.write_text(
        json.dumps(
            {
                "artifact_type": "logmem_run",
                "format_version": 1,
                "memory_setup": "raw-log",
                "model_alias": "terra",
                "seed": seed,
                "status": status,
                "score": score,
                "questions": questions,
            }
        )
    )
    return path


def test_memory_share_per_block_from_hand_made_artifacts(tmp_path):
    # Block b (0-3): First-Step 10*(b+1) s, Memory 5*(b+1) s -> share 50%, 50%, ...
    # Second run: memory 0 in block 1 only.
    handmade(
        tmp_path / "a.json", lambda n: 10 * ((n - 1) // 10 + 1), lambda n: 5 * ((n - 1) // 10 + 1)
    )
    handmade(
        tmp_path / "b.json",
        lambda n: 10 * ((n - 1) // 10 + 1),
        lambda n: 0 if n <= 10 else 5 * ((n - 1) // 10 + 1),
        score=0.7,
        seed=1,
    )
    runs = [load_run_artifact(p) for p in find_artifacts([tmp_path])]
    summary = summarise_artifacts(runs)
    assert [b.first_step_seconds for b in summary.blocks] == [10, 20, 30, 40]
    assert [b.memory_seconds for b in summary.blocks] == [2.5, 10, 15, 20]
    assert [b.memory_share for b in summary.blocks] == pytest.approx([0.25, 0.5, 0.5, 0.5])
    assert (summary.score_mean, summary.score_min, summary.score_max) == pytest.approx(
        (0.6, 0.5, 0.7)
    )
    assert summary.exploratory_queries_per_question == 2


def test_cli_prints_share_table_for_artifact_directory(tmp_path, capsys):
    handmade(tmp_path / "a.json", lambda n: 10, lambda n: 4)
    main(["--artifacts", str(tmp_path)])
    out = capsys.readouterr().out
    assert "Score: mean 0.500" in out
    for label in ("1-10", "11-20", "21-30", "31-40"):
        assert label in out
    assert "40.0%" in out


def test_incomplete_runs_are_counted(tmp_path):
    handmade(tmp_path / "a.json", lambda n: 1, lambda n: 0, status="aborted_spend_limit")
    summary = summarise_artifacts([load_run_artifact(tmp_path / "a.json")])
    assert summary.incomplete_runs == 1


def test_other_json_is_rejected(tmp_path):
    (tmp_path / "x.json").write_text("{}")
    with pytest.raises(ValueError):
        load_run_artifact(tmp_path / "x.json")


def test_a_fake_run_flows_from_the_system_to_the_analysis(tmp_path, capsys):
    db = make_db(tmp_path / "db.sqlite", "name")
    system, _ = build(RawLogMemory(), tmp_path)
    for n in range(1, 41):
        run_question(system, db, n)
    outcomes = [NS(instance_index=i, reward=0.9, success=True) for i in range(40)]
    result = NS(instance_outcomes=outcomes, score=0.9, metrics={"accuracy": 1.0})
    header = {
        "benchmark": "database_exploration",
        "memory_setup": "raw-log",
        "model_alias": "fake",
        "seed": 0,
        "status": "complete",
    }
    artifact = merge_task_result({**system.get_run_artifacts(), **header}, result)
    path = artifact_path(tmp_path, "raw-log", "fake", 0)
    path.write_text(json.dumps(artifact))
    assert artifact["questions"][0]["reward"] == 0.9
    main(["--artifacts", str(path)])
    out = capsys.readouterr().out
    assert "Runs: 1 (0 incomplete)" in out and "Score: mean 0.900" in out
    summary = summarise_artifacts([load_run_artifact(path)])
    assert all(0 < b.memory_share < 1 for b in summary.blocks)
    assert MODEL.model_id in artifact["model"]
