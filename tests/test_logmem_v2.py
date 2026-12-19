"""logmem v2: after the schema-change notice, Facts on affected tables are re-checked ($0).

Real SQLite files before and after a CL-bench-like change (a table gone, a column added next to
the one it supersedes), the scripted fake model, and the real MemoryAgentSystem."""

import sqlite3
from pathlib import Path

from src.interface import Observation, Query
from src.tasks.database_exploration.prompts import QUERY_RESULT_TEMPLATE
from src.tasks.database_exploration.task import DatabaseAction, DatabaseExploration

from logmem import schema
from logmem_study.background import BackgroundStep
from logmem_study.clock import ManualClock
from logmem_study.fake_model import Call, Rule, ScriptedBackend
from logmem_study.ledger import SpendingGuard
from logmem_study.logmem_setup import LogmemMemory, LogmemV2Memory, logmem_background_config
from logmem_study.models import ModelConfig
from logmem_study.provider import Provider
from logmem_study.systems import MemoryAgentSystem

AGENT = ModelConfig("sol", "fake-sol", "medium", 2.0, 0.1, 10.0)
LUNA = ModelConfig("luna", "fake-luna", "medium", 0.1, 0.01, 0.5)
NOTICE = (
    "NOTICE: The live database schema or contents may have changed since your earlier "
    "exploration. Inspect current metadata and data before relying on prior assumptions.\n\n"
)
Q1_SQL = [
    "SELECT prc FROM items_g2 ORDER BY ref_id LIMIT 2",
    "SELECT k FROM attrs_g3 ORDER BY k",
    "SELECT txt FROM notes ORDER BY id",
]


def build_db(path: Path, *, after: bool, notes_value: str = "alpha") -> Path:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE items_g2 (ref_id INTEGER, prc REAL, main_cat TEXT)")
    conn.executemany("INSERT INTO items_g2 VALUES (?, ?, 'toys')", [(1, 10.0), (2, 12.5)])
    conn.execute("CREATE TABLE notes (id INTEGER, txt TEXT)")
    conn.execute("INSERT INTO notes VALUES (1, ?)", (notes_value,))
    if after:
        conn.execute("ALTER TABLE items_g2 ADD COLUMN prc_v2 INTEGER")  # prc is left untouched
        conn.execute("UPDATE items_g2 SET prc_v2 = prc * 100 + 7")
    else:
        conn.execute("CREATE TABLE attrs_g3 (ref_id INTEGER, k TEXT)")
        conn.execute("INSERT INTO attrs_g3 VALUES (1, 'color')")
    conn.commit()
    conn.close()
    return path


def fact(claim, tables, columns, first, last):
    return {
        "claim": claim,
        "tables": tables,
        "columns": columns,
        "first_turn": first,
        "last_turn": last,
    }


FACTS = [  # turns: 1 prompt, 2-3 first query, 4-5 second, 6-7 third
    fact("items_g2.prc is the price", ["items_g2"], ["prc"], 2, 3),
    fact("attrs_g3.k holds attribute keys", ["attrs_g3"], ["k"], 4, 5),
    fact("notes.txt holds the note text", ["notes"], ["txt"], 6, 7),
]


def make_system(tmp_path, memory_cls):
    clock = ManualClock(auto_tick=0.01)
    state = {"question": 0}

    def act(s):
        queries = Q1_SQL if state["question"] == 1 else ["SELECT 1"]
        if s.queries_so_far < len(queries):
            return Call("run_sql", {"sql": queries[s.queries_so_far]})
        return Call("answer", {"value": "x"})

    background = Rule(
        lambda s: True,
        lambda s: Call("submit_facts", {"facts": FACTS if state["question"] == 1 else []}),
    )
    backend = ScriptedBackend(
        clock, rules=[Rule(lambda s: True, act)], background_rules=[background]
    )
    guard = SpendingGuard(tmp_path / "ledger.json", 100.0)
    config = logmem_background_config()
    step = BackgroundStep(Provider(backend, LUNA, clock, guard), config)
    system = MemoryAgentSystem(memory_cls(step), Provider(backend, AGENT, clock, guard), clock)
    return system, state


def run_question(system, state, db: Path, number: int, notice: str = "", metadata=True):
    state["question"] = number
    used = 0
    while True:
        prompt = f"{notice}Question {number}/40\\n\\nWhat?\\nQueries used: {used}"
        meta = {"db_path": str(db)} if metadata else {}
        response = system.respond(
            Query(prompt, DatabaseAction, instance_id=str(number), instance_index=number - 1,
                  metadata=meta)
        )  # fmt: skip
        if response.action.action == "ANSWER":
            system.observe(Observation(f"Question {number}: CORRECT!"))
            return
        used += 1
        conn = sqlite3.connect(db)
        cursor = conn.execute(response.action.content)
        columns = [d[0] for d in cursor.description]
        table = DatabaseExploration.__new__(DatabaseExploration)._format_results(
            columns, cursor.fetchall()
        )  # the environment's own result layout
        conn.close()
        feedback = QUERY_RESULT_TEMPLATE.format(
            queries_used=used, budget=15, remaining=15 - used, result_text=table
        )  # the environment's own feedback text
        system.observe(Observation(feedback, instance_complete=False))


def facts_of(system):
    return system.memory.core.facts.sheet.facts


def test_notice_drops_facts_on_gone_tables_and_annotates_superseded_ones(tmp_path):
    before = build_db(tmp_path / "a.db", after=False)
    after = build_db(tmp_path / "b.db", after=True)
    system, state = make_system(tmp_path, LogmemV2Memory)
    run_question(system, state, before, 1)
    run_question(system, state, after, 2, NOTICE)  # the check runs before Question 2 starts
    facts = facts_of(system)
    assert set(facts) == {1, 3}  # attrs_g3 is gone: its Fact is dropped
    assert "gained column(s) prc_v2" in facts[1].note  # silent staleness: prc still exists
    assert facts[3].note == ""  # notes did not change: untouched
    (drop,) = system.memory.drops
    assert (drop["fact"], drop["trigger"], drop["question"]) == (2, "schema_change", 2)
    assert "attrs_g3" in drop["reason"]
    # The Fact Sheet the agent starts Question 2 with already shows the warning:
    assert "NOTE: schema changed since this was recorded: items_g2 gained column(s) prc_v2" in (
        system._system_prompt
    )
    (check,) = system.memory.schema_checks
    assert check["diff"]["added_columns"] == {"items_g2": ["prc_v2"]}
    assert check["diff"]["removed_tables"] == ["attrs_g3"]
    assert {f["fact"]: f["outcome"] for f in check["facts"]} == {1: "annotated", 2: "dropped"}
    # the supporting query of Fact 1 really was re-run and still returns the same rows
    assert {f["fact"]: f["queries_replayed"] for f in check["facts"]}[1] == 1


def test_without_a_notice_v2_is_exactly_logmem(tmp_path):
    prompts = {}
    for cls in (LogmemMemory, LogmemV2Memory):
        sub = tmp_path / cls.__name__
        sub.mkdir()
        before = build_db(sub / "a.db", after=False)
        after = build_db(sub / "b.db", after=True)
        system, state = make_system(sub, cls)
        run_question(system, state, before, 1)
        run_question(system, state, after, 2)  # the database changed, but no notice was shown
        prompts[cls] = system._system_prompt
        assert set(facts_of(system)) == {1, 2, 3} and not system.memory.drops
    assert prompts[LogmemMemory] == prompts[LogmemV2Memory]


def test_without_a_database_path_in_the_metadata_v2_does_nothing(tmp_path):
    """BIRD gives no live database path and no notice: logmem v2 is logmem there."""
    before = build_db(tmp_path / "a.db", after=False)
    after = build_db(tmp_path / "b.db", after=True)
    system, state = make_system(tmp_path, LogmemV2Memory)
    run_question(system, state, before, 1, metadata=False)
    run_question(system, state, after, 2, NOTICE, metadata=False)
    assert set(facts_of(system)) == {1, 2, 3} and not system.memory.schema_checks


def test_a_supporting_query_that_now_returns_other_rows_drops_the_fact(tmp_path):
    before = build_db(tmp_path / "a.db", after=False)
    after = build_db(tmp_path / "b.db", after=True, notes_value="beta")  # same shape, new value
    conn = sqlite3.connect(after)
    conn.execute("ALTER TABLE notes ADD COLUMN extra TEXT")  # makes `notes` an affected table
    conn.commit()
    conn.close()
    system, state = make_system(tmp_path, LogmemV2Memory)
    run_question(system, state, before, 1)
    run_question(system, state, after, 2, NOTICE)
    assert 3 not in facts_of(system)
    reasons = {d["fact"]: d["reason"] for d in system.memory.drops}
    assert "different rows" in reasons[3] and 1 in facts_of(system)


def test_snapshot_and_diff_see_added_removed_and_retyped(tmp_path):
    a = build_db(tmp_path / "a.db", after=False)
    b = build_db(tmp_path / "b.db", after=True)
    change = schema.diff(schema.snapshot(a), schema.snapshot(b))
    assert change.removed_tables == ["attrs_g3"]
    assert change.added_columns == {"items_g2": ["prc_v2"]}
    assert change.affected_tables == {"attrs_g3", "items_g2"} and not change.empty
    assert schema.diff(schema.snapshot(a), schema.snapshot(a)).empty
    old, new = {"t": {"c": "text"}}, {"t": {"c": "integer", "d": ""}, "u": {}}
    again = schema.diff(old, new)
    assert again.retyped_columns == {"t": ["c"]} and again.added_tables == ["u"]


def test_replay_and_row_comparison_use_the_environments_table_layout(tmp_path):
    db = build_db(tmp_path / "a.db", after=False)
    original = "ref_id | prc\n-------+-----\n1      | 10.0\n2      | 12.5"
    rows = schema.parse_table(original)
    assert rows == [["1", "10.0"], ["2", "12.5"]]
    assert schema.same_rows(
        schema.replay("SELECT ref_id, prc FROM items_g2 ORDER BY ref_id", db), rows
    )
    assert not schema.same_rows(schema.replay("SELECT ref_id, prc FROM items_g2 LIMIT 1", db), rows)
    assert schema.replay("SELECT nope FROM items_g2", db) is None
    for text in ("(no results)", "SQL error: no such table: x", "ERROR: boom"):
        assert schema.parse_table(text) is None
