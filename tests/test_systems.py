import pytest
from harness import make_db, run_question

from logmem_study.clock import ManualClock
from logmem_study.fake_model import Call, Rule, ScriptedBackend
from logmem_study.ledger import SpendingGuard, SpendLimitExceeded
from logmem_study.memory import NoMemory, RawLogMemory, system_prompt
from logmem_study.models import ModelConfig
from logmem_study.provider import Provider
from logmem_study.systems import MemoryAgentSystem

MODEL = ModelConfig("fake", "fake-model", "medium", 1.0, 0.1, 4.0)


def build(memory, tmp_path, rules=None, limit=100.0):
    clock = ManualClock(auto_tick=0.01)
    backend = ScriptedBackend(clock, rules)
    provider = Provider(backend, MODEL, clock, SpendingGuard(tmp_path / "ledger.json", limit))
    return MemoryAgentSystem(memory, provider, clock), backend


@pytest.fixture
def dbs(tmp_path):
    return make_db(tmp_path / "before.db", "name"), make_db(tmp_path / "after.db", "title")


def test_no_memory_explores_then_answers_with_no_memory_tools(tmp_path, dbs):
    system, backend = build(NoMemory(), tmp_path)
    assert run_question(system, dbs[0], 1) == ["QUERY", "ANSWER"]
    assert all(t.name in ("run_sql", "answer") for r in backend.requests for t in r.tools)


def test_raw_log_system_has_memory_tools_and_uses_them_first(tmp_path, dbs):
    system, backend = build(RawLogMemory(), tmp_path)
    run_question(system, dbs[0], 1)
    names = {t.name for t in backend.requests[0].tools}
    assert {"memory_list", "memory_search", "memory_read", "memory_query"} <= names
    assert system.memory_calls[0]["tool"] == "memory_list"


def test_memory_carries_over_session_to_session_within_a_run(tmp_path, dbs):
    system, _ = build(RawLogMemory(), tmp_path)
    assert "No Sessions" in system.memory.call("memory_list", {})
    run_question(system, dbs[0], 1)
    assert "session 1" in system.memory.call("memory_list", {})
    run_question(system, dbs[0], 2)
    listing = system.memory.call("memory_list", {})
    assert "session 1" in listing and "session 2" in listing


def test_session_is_stored_verbatim_with_tool_calls_and_feedback(tmp_path, dbs):
    system, _ = build(RawLogMemory(), tmp_path)
    run_question(system, dbs[0], 1)
    run_question(system, dbs[0], 2)  # its memory_list call is stored in session 2
    first = system.memory.call("memory_read", {"session_id": 1})
    assert "QUERY: SELECT name FROM sqlite_master" in first
    assert "[('products',)]" in first and "FEEDBACK: Question 1: CORRECT!" in first
    second = system.memory.call("memory_read", {"session_id": 2})
    assert "memory_list" in second and "session 1" in second


def test_sql_errors_are_stored_as_turns(tmp_path, dbs):
    rules = [
        Rule(
            lambda s: s.queries_so_far == 0,
            lambda s: Call("run_sql", {"sql": "SELECT * FROM gone"}),
        ),
        Rule(lambda s: True, lambda s: Call("answer", {"value": "x"})),
    ]
    system, _ = build(RawLogMemory(), tmp_path, rules)
    run_question(system, dbs[0], 1)
    assert "SQL error: no such table: gone" in system.memory.call("memory_read", {"session_id": 1})


def test_memory_is_empty_after_reset_and_in_a_new_run(tmp_path, dbs):
    system, _ = build(RawLogMemory(), tmp_path)
    run_question(system, dbs[0], 1)
    system.reset()
    assert "No Sessions" in system.memory.call("memory_list", {})
    assert system.get_run_artifacts()["questions"] == []
    other, _ = build(RawLogMemory(), tmp_path)
    assert "No Sessions" in other.memory.call("memory_list", {})


def test_second_run_does_not_see_first_runs_log_file(tmp_path, dbs):
    a, _ = build(RawLogMemory(), tmp_path)
    run_question(a, dbs[0], 1)
    b, _ = build(RawLogMemory(), tmp_path)
    run_question(b, dbs[0], 1)
    assert "session 2" not in b.memory.call("memory_list", {})


def test_schema_change_notice_before_question_starts_the_next_question(tmp_path, dbs):
    system, _ = build(RawLogMemory(), tmp_path)
    run_question(system, dbs[0], 20)
    notice = "NOTICE: The live database schema may have changed.\n\n"
    run_question(system, dbs[1], 21, notice=notice)
    numbers = [q["number"] for q in system.get_run_artifacts()["questions"]]
    assert numbers == [1, 2]
    assert "session 1" in system.memory.call("memory_list", {})


def test_memory_time_and_first_step_time_recorded_and_consistent(tmp_path, dbs):
    system, _ = build(RawLogMemory(), tmp_path)
    for n in (1, 2, 3):
        run_question(system, dbs[0], n)
    artifact = system.get_run_artifacts()
    assert len(artifact["questions"]) == 3
    for q in artifact["questions"]:
        assert q["first_step_memory_seconds"] > 0
        assert q["first_step_memory_seconds"] <= q["first_step_seconds"]
        for step in q["steps"]:
            assert step["memory_seconds"] <= step["latency_seconds"]
    assert len(artifact["memory_calls"]) == 3
    assert all(c["seconds"] >= 0 for c in artifact["memory_calls"])


def test_no_memory_records_zero_memory_time(tmp_path, dbs):
    system, _ = build(NoMemory(), tmp_path)
    run_question(system, dbs[0], 1)
    q = system.get_run_artifacts()["questions"][0]
    assert q["first_step_memory_seconds"] == 0 and q["first_step_seconds"] > 0


def test_cost_recorded_per_question_and_phase(tmp_path, dbs):
    system, _ = build(RawLogMemory(), tmp_path)
    run_question(system, dbs[0], 1)
    artifact = system.get_run_artifacts()
    q = artifact["questions"][0]
    assert q["cost_usd"]["session"] > 0 and q["cost_usd"]["background"] == 0
    assert {c["phase"] for c in artifact["model_calls"]} == {"session"}
    assert artifact["cost_usd"]["session"] == pytest.approx(q["cost_usd"]["session"])


def test_all_setups_get_the_same_base_prompt_apart_from_the_memory_section():
    plain = system_prompt(NoMemory())
    raw = system_prompt(RawLogMemory())
    assert raw.startswith(plain) and raw != plain


def test_spending_guard_stops_the_run_once_the_limit_is_passed(tmp_path, dbs):
    system, _ = build(NoMemory(), tmp_path, limit=0.0001)
    with pytest.raises(SpendLimitExceeded):
        run_question(system, dbs[0], 1)


def test_spend_persists_across_runs_in_the_ledger(tmp_path, dbs):
    first, _ = build(NoMemory(), tmp_path)
    run_question(first, dbs[0], 1)
    spent = SpendingGuard(tmp_path / "ledger.json").total_usd
    assert spent > 0
    second, _ = build(NoMemory(), tmp_path, limit=spent)  # same ledger file, no room left
    with pytest.raises(SpendLimitExceeded):
        run_question(second, dbs[0], 1)


def test_every_tool_call_is_answered_before_the_next_model_call(tmp_path, dbs):
    system, backend = build(RawLogMemory(), tmp_path)
    run_question(system, dbs[0], 1)
    for request in backend.requests:
        answered = {m.tool_call_id for m in request.messages if m.role == "tool"}
        calls = [c.id for m in request.messages for c in m.tool_calls]
        assert set(calls[:-1]) <= answered  # all but the call being answered by this request


def test_steps_record_each_model_turn_with_its_kind_and_latency(tmp_path, dbs):
    system, _ = build(RawLogMemory(), tmp_path)
    run_question(system, dbs[0], 1)
    first = system.get_run_artifacts()["questions"][0]["steps"][0]
    kinds = [t["kind"] for t in first["turns"]]
    assert kinds[-1] == "action" and kinds[:-1] == ["memory"] * first["memory_calls"]
    assert first["memory_calls"] >= 1
    # step latency = model turns + memory tool execution (+ negligible clock ticks)
    total = sum(t["seconds"] for t in first["turns"]) + first["memory_seconds"]
    assert total == pytest.approx(first["latency_seconds"], abs=0.1)
    system2, _ = build(NoMemory(), tmp_path)
    run_question(system2, dbs[0], 1)
    assert [
        t["kind"] for t in system2.get_run_artifacts()["questions"][0]["steps"][0]["turns"]
    ] == ["action"]
