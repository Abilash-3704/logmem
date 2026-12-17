import pytest
from harness import make_db, run_question

from logmem_study.background import BackgroundConfig, BackgroundStep
from logmem_study.clock import ManualClock
from logmem_study.factsheet import Fact, FactSheet, FactSheetMemory, Source, check_fact
from logmem_study.fake_model import Call, Rule, ScriptedBackend
from logmem_study.ledger import SpendingGuard
from logmem_study.models import ModelConfig
from logmem_study.provider import Phase, Provider
from logmem_study.rawlog import RawLog, Turn
from logmem_study.systems import MemoryAgentSystem

AGENT_MODEL = ModelConfig("sol", "fake-sol", "medium", 2.0, 0.1, 10.0)
LUNA = ModelConfig("luna", "fake-luna", "medium", 0.1, 0.01, 0.5)


def facts_call(*facts):
    return [Rule(lambda s: True, lambda s: Call("submit_facts", {"facts": list(facts)}))]


# In a Session run by the harness, turns are: 1 user prompt, 2 QUERY, 3 query result,
# 4 ANSWER, 5 FEEDBACK. The query names `products` (a name only in a result would not count).
GOOD = {"claim": "products table exists", "tables": ["products"], "first_turn": 2, "last_turn": 3}


def build(tmp_path, background_rules, **memory_kwargs):
    clock = ManualClock(auto_tick=0.01)
    backend = ScriptedBackend(clock, background_rules=background_rules)
    guard = SpendingGuard(tmp_path / "ledger.json", 100.0)
    provider = Provider(backend, AGENT_MODEL, clock, guard)
    step = BackgroundStep(Provider(backend, LUNA, clock, guard))
    memory = FactSheetMemory(step, **memory_kwargs)
    return MemoryAgentSystem(memory, provider, clock), backend


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path / "db.sqlite", "name")


def test_facts_from_session_n_appear_in_session_n_plus_1_prompt(tmp_path, db):
    system, backend = build(tmp_path, facts_call(GOOD))
    run_question(system, db, 1)
    assert "products table exists" not in backend.requests[0].system
    before = len(backend.requests)
    run_question(system, db, 2)
    session_two = [r for r in backend.requests[before:] if r.phase is Phase.SESSION]
    assert "products table exists" in session_two[0].system
    assert "source: session 1 turns 2-3" in session_two[0].system


@pytest.mark.parametrize("new_id", [0, None])
def test_id_zero_or_null_means_a_new_fact(tmp_path, db, new_id):
    # Real Luna sends `"id": 0` for every new Fact; that must not be read as "update Fact 0".
    system, backend = build(tmp_path, facts_call({**GOOD, "id": new_id}))
    run_question(system, db, 1)
    assert [f.claim for f in system.memory.sheet.facts.values()] == ["products table exists"]
    assert system.memory.rejections == []


def test_background_step_runs_on_luna_input_is_session_and_sheet_cost_is_separate(tmp_path, db):
    system, backend = build(tmp_path, facts_call(GOOD))
    run_question(system, db, 1)
    run_question(system, db, 2)
    background = [r for r in backend.requests if r.phase is Phase.BACKGROUND]
    assert len(background) == 2  # one per finished Session
    assert "products table exists" in background[1].messages[0].content  # current Fact Sheet
    assert "QUERY: SELECT name FROM sqlite_master" in background[0].messages[0].content
    art = system.get_run_artifacts()
    assert {c["model"] for c in art["model_calls"] if c["phase"] == "background"} == {"fake-luna"}
    assert {c["model"] for c in art["model_calls"] if c["phase"] == "session"} == {"fake-sol"}
    assert art["cost_usd"]["background"] > 0 and art["cost_usd"]["session"] > 0
    q1 = art["questions"][0]["cost_usd"]
    assert q1["background"] > 0 and q1["session"] > 0


def test_fact_with_missing_source_turns_is_rejected(tmp_path, db):
    bad = {**GOOD, "first_turn": 2, "last_turn": 99}
    system, _ = build(tmp_path, facts_call(bad))
    run_question(system, db, 1)
    assert not system.memory.sheet.facts
    assert "do not exist" in system.memory.rejections[0]["reason"]


def test_fact_naming_unseen_table_or_column_is_rejected(tmp_path, db):
    ghost_table = {**GOOD, "tables": ["orders"]}
    ghost_column = {**GOOD, "columns": ["price"]}
    system, _ = build(tmp_path, facts_call(ghost_table, ghost_column, GOOD))
    run_question(system, db, 1)
    assert [f.claim for f in system.memory.sheet.facts.values()] == ["products table exists"]
    assert len(system.memory.rejections) == 2


def test_names_only_in_a_failed_query_do_not_count(tmp_path):
    log = RawLog(tmp_path / "raw.db")
    turns = [
        Turn("user", "Question 1", "t"),
        Turn("assistant", "QUERY: SELECT * FROM ghosts", "t"),
        Turn("user", "SQL error: no such table: ghosts", "t"),
    ]
    sid = log.add_session(1, turns, "t", "t")
    fact = Fact(1, "c", ["ghosts"], [], Source(sid, 1, 3))
    assert "never appeared in a successful query" in check_fact(fact, log)
    assert "does not exist" in check_fact(Fact(2, "c", [], [], Source(sid + 1, 1, 1)), log)


def test_fact_sheet_caps_facts_and_tokens_and_evicts_least_used_first():
    def fact(i, used=0):
        return Fact(i, "x" * 40, [], [], Source(1, 1, 1), times_used=used)

    sheet = FactSheet(max_facts=3, max_tokens=10_000)
    for i, used in [(1, 5), (2, 0), (3, 3)]:
        sheet.put(fact(i, used), set())
    evicted = sheet.put(fact(4), {4})
    assert [f.id for f in evicted] == [2]  # least used; the new Fact is protected
    assert set(sheet.facts) == {1, 3, 4}

    small = FactSheet(max_facts=40, max_tokens=60)
    for i in range(1, 8):
        small.put(fact(i, used=i), {i})
    assert small.tokens() <= 60 and 1 not in small.facts and 7 in small.facts


def test_caps_are_configurable_on_the_setup(tmp_path, db):
    many = [{**GOOD, "claim": f"claim {i}"} for i in range(5)]
    system, _ = build(tmp_path, facts_call(*many), max_facts=2)
    run_question(system, db, 1)
    assert len(system.memory.sheet.facts) == 2


def test_update_replaces_a_fact_and_keeps_usage_markers(tmp_path, db):
    rules = [
        Rule(
            lambda s: "products table exists" not in (s.last_result or ""),
            lambda s: Call("submit_facts", {"facts": [GOOD]}),
        ),
        Rule(
            lambda s: True,
            lambda s: Call(
                "submit_facts",
                {"facts": [{**GOOD, "id": 1, "claim": "products has id and name"}]},
            ),
        ),
    ]
    system, _ = build(tmp_path, rules)
    run_question(system, db, 1)
    run_question(system, db, 2)
    facts = system.memory.sheet.facts
    assert list(facts) == [1] and facts[1].claim == "products has id and name"
    assert facts[1].times_loaded == 1
    assert facts[1].source.session_id == 2


def test_background_config_is_shared_and_extensible():
    base = BackgroundConfig()
    assert base.model == "luna"
    extended = BackgroundConfig(
        extra_prompt="Also emit index entries.", extra_outputs={"index": {"type": "array"}}
    )
    assert "index" in extended.tool().parameters["properties"]
    assert "Also emit index entries." in extended.instructions
    assert "index" not in base.tool().parameters["properties"]


def test_reset_empties_the_sheet_and_background_calls(tmp_path, db):
    system, _ = build(tmp_path, facts_call(GOOD))
    run_question(system, db, 1)
    system.reset()
    assert not system.memory.sheet.facts and system.get_run_artifacts()["model_calls"] == []


def test_usage_markers_count_loaded_facts_whose_tables_the_session_queried(tmp_path, db):
    agent_rules = [
        Rule(
            lambda s: s.queries_so_far == 0,
            lambda s: Call("run_sql", {"sql": "SELECT name FROM products"}),
        ),
        Rule(lambda s: True, lambda s: Call("answer", {"value": "x"})),
    ]
    clock = ManualClock(auto_tick=0.01)
    backend = ScriptedBackend(clock, agent_rules, background_rules=facts_call(GOOD))
    guard = SpendingGuard(tmp_path / "ledger.json", 100.0)
    memory = FactSheetMemory(BackgroundStep(Provider(backend, LUNA, clock, guard)))
    system = MemoryAgentSystem(memory, Provider(backend, AGENT_MODEL, clock, guard), clock)
    run_question(system, db, 1)
    run_question(system, db, 2)
    fact = next(iter(memory.sheet.facts.values()))
    assert (fact.times_loaded, fact.times_used) == (1, 1)
