import dataclasses
from pathlib import Path

import pytest
from harness import make_db, run_question

from logmem import Logmem, Turn
from logmem_study.background import DEFAULT_BACKGROUND_CONFIG, BackgroundStep
from logmem_study.batch import main as batch_main
from logmem_study.clock import ManualClock
from logmem_study.factsheet import FactSheetMemory
from logmem_study.fake_model import Call, Rule, ScriptedBackend
from logmem_study.ledger import SpendingGuard
from logmem_study.logmem_setup import LogmemMemory, logmem_background_config
from logmem_study.memory import BASE_PROMPT, NoMemory, RawLogMemory, system_prompt
from logmem_study.models import ModelConfig
from logmem_study.provider import Phase, Provider
from logmem_study.systems import MemoryAgentSystem

AGENT_MODEL = ModelConfig("sol", "fake-sol", "medium", 2.0, 0.1, 10.0)
LUNA = ModelConfig("luna", "fake-luna", "medium", 0.1, 0.01, 0.5)


def session(*sqls, error_on=()):
    turns = [Turn("user", "Question 1/40 How many reviews?", "t")]
    for sql in sqls:
        turns.append(Turn("assistant", f"QUERY: {sql}", "t"))
        bad = sql in error_on
        turns.append(Turn("user", "SQL error: no such table: x" if bad else "[(1,)]", "t"))
    return turns


@pytest.fixture
def mem():
    m = Logmem()
    yield m
    m.close()


def add(mem, turns, summary="", tables=(), n=1):
    sid = mem.add_session(n, turns, "t", "t")
    mem.add_index_entry(sid, n, turns, {"summary": summary, "tables": list(tables)})
    return sid


def test_one_index_entry_per_session_with_sql_errors_and_pointer(mem):
    turns = session("SELECT * FROM reviews", "SELECT * FROM nope", error_on=("SELECT * FROM nope",))
    sid = add(mem, turns, "line1\nline2\nline3\nline4", ["reviews", "ghost"])
    (entry,) = mem.index.all()
    assert entry.session_id == sid and entry.last_turn == len(turns)
    assert entry.summary.count("\n") == 2  # at most 3 lines
    assert entry.tables == ["reviews"]  # "ghost" is in no SQL
    assert entry.queries == [("SELECT * FROM reviews", False), ("SELECT * FROM nope", True)]
    assert entry.stale and "stale" in entry.render() and f"session {sid}" in entry.render()


def test_entry_is_written_even_without_a_model_proposal(mem):
    sid = mem.add_session(2, session("SELECT 1"), "t", "t")
    mem.add_index_entry(sid, 2, session("SELECT 1"), None)
    assert "Question 2" in mem.index.all()[0].summary


def test_recall_or_matching_and_stemming(mem):
    add(mem, session("SELECT 1"), "the agent counted reviews")
    add(mem, session("SELECT 2"), "something unrelated", n=2)
    found = mem.recall("reviewed banana").entries
    assert [e.session_id for e in found] == [1]


def test_search_by_table_name_finds_past_sessions(mem):
    add(mem, session("SELECT * FROM order_items"), "x", ["order_items"])
    add(mem, session("SELECT * FROM users"), "y", ["users"], n=2)
    assert [e.session_id for e in mem.recall("order_items").entries] == [1]


def test_newer_entries_rank_first_for_the_same_tables(mem):
    for n in (1, 2, 3):
        add(mem, session("SELECT * FROM products"), "p", ["products"], n=n)
    assert [e.session_id for e in mem.recall("products").entries] == [3, 2, 1]


def test_empty_recall_lists_all_entries_and_a_miss_hints_at_search(mem):
    assert "search" in mem.recall("anything").render()
    add(mem, session("SELECT 1"), "a")
    add(mem, session("SELECT 2"), "b", n=2)
    assert len(mem.recall("").entries) == 2 and mem.recall("").hint == ""
    miss = mem.recall("zzzz")
    assert miss.empty and "`search`" in miss.render()


def test_recall_returns_facts_with_pointers(mem):
    sid = add(mem, session("SELECT * FROM products"), "p", ["products"])
    mem.apply_facts(
        sid,
        [
            {
                "claim": "products holds items",
                "tables": ["products"],
                "first_turn": 2,
                "last_turn": 3,
            }
        ],
    )
    out = mem.recall("item").render()
    assert "products holds items" in out and "source: session 1 turns 2-3" in out


def test_describe_and_query_search(mem):
    add(mem, session("SELECT 1"), "a")
    text = mem.describe()
    assert "CREATE TABLE turns" in text and "turns_fts_" not in text
    assert "Fact Sheet: 0 Facts" in text and "Index: 1 entries" in text
    assert "(1,)" in mem.search("1") or "session" in mem.search("reviews")
    assert (
        "refused" in mem.query("DELETE FROM turns").lower()
        or "error" in mem.query("DELETE FROM turns").lower()
    )


def test_logmem_package_imports_nothing_from_study_code():
    for path in Path(__import__("logmem").__file__).parent.glob("*.py"):
        assert "logmem_study" not in path.read_text(), path


# ---- the Memory Setup and fairness --------------------------------------------------------


def build(tmp_path, memory_cls, config, rules):
    clock = ManualClock(auto_tick=0.01)
    backend = ScriptedBackend(clock, background_rules=rules)
    guard = SpendingGuard(tmp_path / "ledger.json", 100.0)
    step = BackgroundStep(Provider(backend, LUNA, clock, guard), config)
    memory = memory_cls(step)
    return MemoryAgentSystem(memory, Provider(backend, AGENT_MODEL, clock, guard), clock), backend


ENTRY = {"summary": "looked at products", "tables": ["products"]}
FACT = {"claim": "products table exists", "tables": ["products"], "first_turn": 2, "last_turn": 3}


def test_logmem_run_writes_entry_and_agent_can_recall(tmp_path):
    db = make_db(tmp_path / "db.sqlite", "name")
    rules = [
        Rule(
            lambda s: True, lambda s: Call("submit_facts", {"facts": [FACT], "index_entry": ENTRY})
        )
    ]
    system, backend = build(tmp_path, LogmemMemory, logmem_background_config(), rules)
    run_question(system, db, 1)
    run_question(system, db, 2)
    core = system.memory.core
    assert (
        len(core.index.entries) == 2 and core.index.all()[0].tables == []
    )  # the SQL never names it
    names = {t.name for t in backend.requests[0].tools}
    assert {"recall", "search", "query", "describe"} <= names
    assert "products table exists" in system.memory.call("recall", {"query": "products"})
    assert "Index" in system.memory.call("recall", {})
    assert "turns" in system.memory.call("describe", {})
    system.reset()
    assert not system.memory.core.index.entries


def test_fact_sheet_and_logmem_background_steps_are_identical_apart_from_the_index():
    base, lm = DEFAULT_BACKGROUND_CONFIG, logmem_background_config()
    assert lm.model == base.model == "luna"
    assert dataclasses.replace(lm, extra_prompt="", extra_outputs={}) == base
    assert lm.instructions.startswith(base.instructions)
    base_props, lm_props = base.tool().parameters["properties"], lm.tool().parameters["properties"]
    assert set(lm_props) - set(base_props) == {"index_entry"}
    assert {k: lm_props[k] for k in base_props} == base_props


def test_background_requests_differ_only_by_index_additions(tmp_path):
    db = make_db(tmp_path / "db.sqlite", "name")
    rules = [Rule(lambda s: True, lambda s: Call("submit_facts", {"facts": []}))]
    requests = {}
    for cls, cfg in (
        (FactSheetMemory, DEFAULT_BACKGROUND_CONFIG),
        (LogmemMemory, logmem_background_config()),
    ):
        system, backend = build(tmp_path, cls, cfg, rules)
        run_question(system, db, 1)
        requests[cls] = next(r for r in backend.requests if r.phase is Phase.BACKGROUND)
    fs, lm = requests[FactSheetMemory], requests[LogmemMemory]
    header = "Finished Session"  # the Sessions differ (logmem's has memory tool calls)
    assert lm.messages[0].content.split(header)[0] == fs.messages[0].content.split(header)[0]
    assert lm.system.startswith(fs.system)


def test_all_memory_setups_share_the_base_prompt_apart_from_memory_sections(tmp_path):
    clock = ManualClock()
    backend = ScriptedBackend(clock)
    step = BackgroundStep(Provider(backend, LUNA, clock, SpendingGuard(tmp_path / "l.json", 1.0)))
    for memory in (NoMemory(), RawLogMemory(), FactSheetMemory(step), LogmemMemory(step)):
        prompt = system_prompt(memory)
        assert prompt.startswith(BASE_PROMPT)
        assert prompt == BASE_PROMPT + (
            f"\n\n{memory.prompt_section()}" if memory.prompt_section() else ""
        )


def test_logmem_is_registered_and_listed_by_batch_dry_run(capsys):
    assert batch_main(["--setups", "logmem", "--models", "luna", "--seeds", "0", "--dry-run"]) == 0
    assert "logmem" in capsys.readouterr().out
    from src.registry import SYSTEMS_REGISTRY

    assert "logmem_logmem" in SYSTEMS_REGISTRY
