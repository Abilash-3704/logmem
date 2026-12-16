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
    assert [b.tool_seconds for b in summary.blocks] == [2.5, 10, 15, 20]
    # handmade artifacts carry no per-turn data: memory overhead cannot be computed
    assert [b.memory_overhead_seconds for b in summary.blocks] == [None] * 4
    assert [b.memory_share for b in summary.blocks] == [None] * 4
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
    assert "tool execution" in out.lower() and "not computable" in out.lower()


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
    assert "1 Run(s) (0 incomplete)" in out and "Score: mean 0.900" in out
    summary = summarise_artifacts([load_run_artifact(path)])
    assert all(0 < b.memory_share < 1 for b in summary.blocks)
    assert all(b.memory_overhead_seconds > b.tool_seconds for b in summary.blocks)
    assert MODEL.model_id in artifact["model"]


def turns_artifact(path, setup, step_turns, tool_seconds, seed=0, first_step=None):
    """A format-1 artifact whose every Question has one step of `step_turns` (kind, seconds),
    with `tool_seconds` of memory tool execution inside it."""
    turns = [{"kind": k, "seconds": s} for k, s in step_turns]
    memory_calls = sum(1 for k, _ in step_turns if k == "memory")
    latency = sum(s for _, s in step_turns) + tool_seconds
    questions = [
        {
            "number": n,
            "first_step_seconds": latency,
            "first_step_memory_seconds": tool_seconds,
            "memory_seconds": tool_seconds,
            "exploratory_queries": 0,
            "steps": [
                {
                    "action": "ANSWER",
                    "latency_seconds": latency,
                    "memory_seconds": tool_seconds,
                    "memory_calls": memory_calls,
                    "turns": turns,
                }
            ],
        }
        for n in range(1, 41)
    ]
    path.write_text(
        json.dumps(
            {
                "artifact_type": "logmem_run",
                "format_version": 1,
                "memory_setup": setup,
                "model_alias": "luna",
                "seed": seed,
                "status": "complete",
                "questions": questions,
            }
        )
    )
    return path


def test_memory_overhead_counts_memory_turn_latency_plus_tool_execution(tmp_path):
    # Two memory turns (2 s + 3 s), an action turn (4 s), 1 s of tool execution:
    # overhead 2 + 3 + 1 = 6 s of a 10 s first step.
    path = turns_artifact(
        tmp_path / "a.json", "raw-log", [("memory", 2), ("memory", 3), ("action", 4)], 1.0
    )
    [block, *_] = summarise_artifacts([load_run_artifact(path)]).blocks
    assert block.memory_calls == 2
    assert block.turns_before_first_action == 2
    assert block.tool_seconds == pytest.approx(1.0)
    assert block.memory_overhead_seconds == pytest.approx(6.0)
    assert block.first_step_seconds == pytest.approx(10.0)
    assert block.memory_share == pytest.approx(0.6)


def test_no_memory_has_zero_overhead(tmp_path):
    path = turns_artifact(tmp_path / "n.json", "no-memory", [("action", 4)], 0.0)
    [block, *_] = summarise_artifacts([load_run_artifact(path)]).blocks
    assert (block.memory_calls, block.turns_before_first_action) == (0, 0)
    assert block.memory_overhead_seconds == 0 and block.memory_share == 0


def legacy(path, steps, model_seconds, memory_seconds):
    """An artifact as written before per-turn recording: steps and model_calls but no turns."""
    questions, calls = [], []
    for n in range(1, 41):
        q_steps, used = [], 0
        for memory_calls in steps:
            turns = model_seconds[used : used + memory_calls + 1]
            used += memory_calls + 1
            tool = memory_seconds if memory_calls else 0.0
            calls += [{"phase": "session", "question": n, "seconds": s} for s in turns]
            q_steps.append(
                {
                    "action": "ANSWER",
                    "latency_seconds": sum(turns) + tool,
                    "memory_seconds": tool,
                    "memory_calls": memory_calls,
                }
            )
        questions.append(
            {
                "number": n,
                "first_step_seconds": q_steps[0]["latency_seconds"],
                "first_step_memory_seconds": memory_seconds,
                "memory_seconds": sum(st["memory_seconds"] for st in q_steps),
                "exploratory_queries": 0,
                "steps": q_steps,
            }
        )
    path.write_text(
        json.dumps(
            {
                "artifact_type": "logmem_run",
                "format_version": 1,
                "memory_setup": "raw-log",
                "model_alias": "luna",
                "seed": 0,
                "status": "complete",
                "questions": questions,
                "model_calls": calls,
            }
        )
    )
    return path


def test_per_turn_latency_is_recovered_from_older_artifacts(tmp_path):
    # Steps with 2 and 0 memory calls; model turns 2, 3, 4 s then 5 s; 1 s tool time in step 1.
    path = legacy(tmp_path / "old.json", [2, 0], [2, 3, 4, 5], 1.0)
    run = load_run_artifact(path)
    q = run.questions[0]
    assert (q.memory_calls, q.turns_before_first_action) == (2, 2)
    assert q.first_step_overhead_seconds == pytest.approx(2 + 3 + 1.0)
    # step 2 is a single action turn (5 s): no memory overhead
    assert q.overhead_seconds == pytest.approx(6.0)
    assert q.derived is True


def test_older_artifacts_whose_turns_cannot_be_matched_are_not_guessed(tmp_path):
    path = legacy(tmp_path / "old.json", [2], [2, 3, 4], 1.0)
    data = json.loads(path.read_text())
    data["model_calls"] = []  # nothing to recover turns from
    path.write_text(json.dumps(data))
    q = load_run_artifact(path).questions[0]
    assert q.memory_calls == 2  # known exactly from the steps
    assert q.turns_before_first_action is None and q.overhead_seconds is None
    summary = summarise_artifacts([load_run_artifact(path)])
    assert summary.blocks[0].memory_overhead_seconds is None


def test_side_by_side_first_step_time_per_setup(tmp_path, capsys):
    turns_artifact(tmp_path / "a.json", "no-memory", [("action", 4)], 0.0)
    turns_artifact(tmp_path / "b.json", "raw-log", [("memory", 2), ("action", 4)], 1.0)
    main(["--artifacts", str(tmp_path)])
    out = capsys.readouterr().out
    side = [ln for ln in out.splitlines() if ln.startswith("1-10")]
    # the side-by-side table lists setups as columns: no-memory 4.0 s, raw-log 7.0 s
    assert any("4.0" in ln and "7.0" in ln for ln in side)
    assert out.index("no-memory") < out.index("raw-log")
    assert "Memory overhead" in out and "tool execution" in out


def test_nudge_turns_in_older_artifacts_are_not_counted_as_memory_overhead(tmp_path):
    # Two model turns (2 s, 3 s) but no memory call: the first was a nudge, not memory work.
    path = legacy(tmp_path / "old.json", [1], [2, 3], 0.0)
    data = json.loads(path.read_text())
    for q in data["questions"]:
        q["steps"][0]["memory_calls"] = 0
    path.write_text(json.dumps(data))
    q = load_run_artifact(path).questions[0]
    assert q.turns_before_first_action == 1
    assert q.first_step_overhead_seconds == 0 and q.memory_calls == 0
    # one memory call but two turns before the action: a nudge among them cannot be located
    for q in data["questions"]:
        q["steps"][0]["memory_calls"] = 1
        q["steps"][0]["memory_seconds"] = 0.0
    data["questions"][0]["steps"][0]["latency_seconds"] = 2 + 3 + 4
    data["model_calls"] = [
        {"phase": "session", "question": n, "seconds": s} for n in range(1, 41) for s in (2, 3, 4)
    ]
    path.write_text(json.dumps(data))
    assert load_run_artifact(path).questions[0].overhead_seconds is None
