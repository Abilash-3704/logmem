"""logmem v2: after the schema-change notice, Facts on affected tables are re-checked ($0).

Real SQLite files before and after a CL-bench-like change (a table gone, a column added next to
the one it supersedes), the scripted fake model, and the real MemoryAgentSystem."""

import sqlite3
from pathlib import Path

from src.interface import Observation, Query
from src.tasks.database_exploration.prompts import QUERY_RESULT_TEMPLATE
from src.tasks.database_exploration.task import DatabaseAction, DatabaseExploration

from logmem import Logmem, Turn, schema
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
    assert {f["fact"]: f["outcome"] for f in check["facts"]} == {
        1: "annotated",
        2: "dropped",
        3: "kept",
    }
    # the supporting query of Fact 1 really was re-run and still returns the same rows
    assert {f["fact"]: f.get("queries_replayed") for f in check["facts"]}[1] == 1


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


def show(db: Path, sql: str) -> str:
    """The environment's own feedback text for `sql` on `db`."""
    conn = sqlite3.connect(db)
    cursor = conn.execute(sql)
    columns = [d[0] for d in cursor.description]
    table = DatabaseExploration.__new__(DatabaseExploration)._format_results(
        columns, cursor.fetchall()
    )
    conn.close()
    return QUERY_RESULT_TEMPLATE.format(queries_used=1, budget=15, remaining=14, result_text=table)


def core_with_fact(sql, db, *, tables=("items_g2",), columns=("ref_id",), feedback=None):
    """A bare logmem core holding one Fact, supported by `sql` as run on `db` (Session 1)."""
    core = Logmem()
    turns = [
        Turn("user", "Question 1/40 x", "t"),
        Turn("assistant", f"QUERY: {sql}", "t"),
        Turn("user", feedback or show(db, sql), "t"),
    ]
    sid = core.add_session(1, turns, "t", "t")
    claim = "a fact about " + tables[0]
    proposal = fact(claim, list(tables), list(columns), 2, 3)
    core.apply_facts(sid, [proposal])
    assert set(core.facts.sheet.facts) == {1}, core.facts.rejections
    return core


def recheck(core, before: Path, after: Path):
    change = schema.diff(schema.snapshot(before), schema.snapshot(after))
    report = core.recheck_schema(change, str(after), 2)
    (entry,) = report["facts"]
    return entry


def two_dbs(tmp_path, *, mutate=None, add_column_to="items_g2"):
    before = build_db(tmp_path / "a.db", after=False)
    after = build_db(tmp_path / "b.db", after=False)
    conn = sqlite3.connect(after)
    if mutate:
        mutate(conn)
    conn.execute(f"ALTER TABLE {add_column_to} ADD COLUMN extra TEXT")  # the table is affected
    conn.commit()
    conn.close()
    return before, after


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
    _, statements = schema.snapshot_counted(a)
    assert statements == 1 + 3  # the table list plus one PRAGMA per table


def test_environment_layout_real_null_long_text_and_a_pipe_inside_a_value(tmp_path):
    db = tmp_path / "v.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE items_g2 (ref_id INTEGER, price REAL, note TEXT)")
    long_text = "word " * 120  # a long cell: the environment shows it whole
    conn.executemany(
        "INSERT INTO items_g2 VALUES (?, ?, ?)",
        [(1, 0.1 + 0.2, "a | b"), (2, None, long_text), (3, 12.5, None), (4, 1e-7, "x\ny")],
    )
    conn.commit()
    conn.close()
    sql = "SELECT ref_id, price, note FROM items_g2 ORDER BY ref_id"
    parsed = schema.parse_table(show(db, sql))
    assert not parsed.problem
    assert parsed.rows[0] == ["1", "0.30000000000000004", "a | b"]  # the pipe stays in its cell
    assert parsed.rows[1][1:] == ["NULL", long_text.strip()]
    assert parsed.rows[3][2] == "x y"  # the environment collapses newlines
    again = schema.replay(sql, db)
    assert again.status == "ok" and schema.same_rows(again.rows, parsed.rows)


def test_comparison_is_a_multiset_with_number_tolerance_and_collapsed_whitespace():
    same = schema.same_rows
    assert same([["1", "x"], ["2", "y"]], [["2", "y"], ["1", "x"]])  # another order
    assert same([["0.30000000000000004"]], [["0.3"]]) and same([["10"]], [["10.0"]])
    assert not same([["10.1"]], [["10.2"]])
    assert same([["a   b "]], [["a b"]]) and same([["NULL"]], [["NULL"]])
    assert not same([["NULL"]], [["0"]]) and not same([["1"], ["1"]], [["1"]])


def test_a_truncated_or_unparseable_original_is_unverifiable():
    rows = "\n".join(f"{i}" for i in range(50))
    shown = f"Query result (1/15 queries used, 14 remaining):\n\nn\n-\n{rows}"
    assert schema.parse_table(shown + "\n... (showing first 50 rows)").problem
    assert schema.parse_table(shown + "\n[truncated: 9 rows / 40 chars omitted]").problem
    assert schema.parse_table("(no results)").problem
    assert schema.parse_table("a  | b\n---+---\n1  | 2 | 3").problem  # does not fit the widths


def test_only_a_missing_object_drops_a_fact_on_replay(tmp_path):
    def drop_old_column(conn):
        conn.execute("ALTER TABLE items_g2 DROP COLUMN main_cat")

    before, after = two_dbs(tmp_path, mutate=drop_old_column)
    # The Fact does not list `main_cat`, so only the replay can notice it is gone.
    core = core_with_fact("SELECT main_cat FROM items_g2 ORDER BY ref_id", before)
    entry = recheck(core, before, after)
    assert entry["outcome"] == "dropped" and entry["verification"] == "missing"
    assert "no such column" in entry["reason"]


def test_a_timeout_or_other_error_is_unverifiable_not_a_drop(tmp_path, monkeypatch):
    before, after = two_dbs(tmp_path)
    slow = (
        "SELECT count(*) FROM items_g2, (WITH RECURSIVE c(x) AS "
        "(SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 300000000) SELECT x FROM c)"
    )
    monkeypatch.setattr(schema, "REPLAY_SECONDS", 0.05)
    # The supporting query is the slow one; its recorded result is a real table.
    core = core_with_fact(slow, before, columns=("x",), feedback=show(before, "SELECT 1 AS n"))
    entry = recheck(core, before, after)
    assert entry["outcome"] == "annotated" and "replay timeout" in entry["verification"]
    errored = core_with_fact(
        "SELECT ref_id, json_extract('{', '$') FROM items_g2",
        before,
        columns=("ref_id",),
        feedback=show(before, "SELECT 1 AS n"),
    )
    entry = recheck(errored, before, after)
    assert entry["outcome"] == "annotated" and "replay error" in entry["verification"]


def test_same_rows_in_another_order_do_not_drop_but_other_rows_do(tmp_path):
    before = build_db(tmp_path / "a.db", after=False)
    conn = sqlite3.connect(before)
    conn.execute("INSERT INTO notes VALUES (2, 'beta')")
    conn.commit()
    conn.close()
    after = tmp_path / "b.db"
    conn = sqlite3.connect(after)
    conn.execute("CREATE TABLE items_g2 (ref_id INTEGER, prc REAL, main_cat TEXT)")
    conn.execute("CREATE TABLE notes (id INTEGER, txt TEXT)")
    conn.executemany("INSERT INTO notes VALUES (?, ?)", [(2, "beta"), (1, "alpha")])  # reversed
    conn.execute("ALTER TABLE notes ADD COLUMN extra TEXT")
    conn.commit()
    conn.close()
    sql = "SELECT txt FROM notes"  # no ORDER BY, no LIMIT: comparable as a multiset
    kept = recheck(core_with_fact(sql, before, tables=("notes",), columns=("txt",)), before, after)
    assert kept["outcome"] == "annotated" and "unchanged" in kept["verification"]
    conn = sqlite3.connect(after)
    conn.execute("UPDATE notes SET txt = 'gamma' WHERE id = 2")
    conn.commit()
    conn.close()
    core = core_with_fact(sql, before, tables=("notes",), columns=("txt",))
    assert recheck(core, before, after)["outcome"] == "dropped"


def test_limit_without_order_by_is_unverifiable(tmp_path):
    before = build_db(tmp_path / "a.db", after=False)
    after = tmp_path / "b.db"
    conn = sqlite3.connect(after)
    conn.execute("CREATE TABLE items_g2 (ref_id INTEGER, prc REAL, main_cat TEXT, extra TEXT)")
    conn.execute("INSERT INTO items_g2 VALUES (99, 1.0, 'other', NULL)")  # other rows entirely
    conn.commit()
    conn.close()
    core = core_with_fact("SELECT ref_id FROM items_g2 LIMIT 1", before)
    entry = recheck(core, before, after)
    assert entry["outcome"] == "annotated" and "LIMIT without ORDER BY" in entry["verification"]
    assert schema.limit_without_order("select a from t limit 3")
    assert not schema.limit_without_order("select a from t order by a limit 3")


def test_memory_side_queries_are_counted_per_question_in_the_artifact(tmp_path):
    before = build_db(tmp_path / "a.db", after=False)
    after = build_db(tmp_path / "b.db", after=True)
    system, state = make_system(tmp_path, LogmemV2Memory)
    run_question(system, state, before, 1)
    run_question(system, state, after, 2, NOTICE)
    questions = system.get_run_artifacts()["questions"]
    assert questions[0]["memory_side_queries"] == {"schema": 4, "replays": 0}  # list + 3 PRAGMAs
    second = questions[1]["memory_side_queries"]
    assert (
        second["schema"] == 3 and second["replays"] >= 1
    )  # items_g2, notes (+ list) read; replays


def core_with_session(queries, db, *, tables, columns, first=2, last=None):
    """A bare core whose one Session ran `queries` (SQL, run on `db`); one Fact over turns."""
    core = Logmem()
    turns = [Turn("user", "Question 1/40 x", "t")]
    for sql in queries:
        turns += [Turn("assistant", f"QUERY: {sql}", "t"), Turn("user", show(db, sql), "t")]
    sid = core.add_session(1, turns, "t", "t")
    proposal = fact("a fact", list(tables), list(columns), first, last or len(turns))
    core.apply_facts(sid, [proposal])
    assert set(core.facts.sheet.facts) == {1}, core.facts.rejections
    return core


def test_introspection_queries_are_not_replayed(tmp_path):
    before, after = two_dbs(tmp_path)
    sql = "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name = 'items_g2'"
    core = core_with_session([sql], before, tables=["items_g2"], columns=["name"])
    entry = recheck(
        core, before, after
    )  # the DDL text differs after the change: that proves nothing
    assert entry["outcome"] == "annotated" and entry["queries_replayed"] == 0
    for text in (sql, "PRAGMA table_info(items_g2)", ".schema items_g2", ".tables",
                 "SELECT * FROM pragma_table_info('items_g2')"):  # fmt: skip
        assert schema.is_introspection(text)
    assert not schema.is_introspection("SELECT name FROM items_g2")


def test_a_query_that_uses_none_of_the_facts_columns_is_not_replayed(tmp_path):
    """The F10 case: the Fact names ref_id; a query in its turns groups by main_cat, whose rows
    changed. Only the query that uses ref_id counts."""
    before, after = two_dbs(tmp_path)
    conn = sqlite3.connect(after)
    conn.execute("UPDATE items_g2 SET main_cat = 'books'")  # the main_cat grouping now differs
    conn.commit()
    conn.close()
    other = "SELECT main_cat, COUNT(*) FROM items_g2 GROUP BY main_cat"
    own = "SELECT ref_id FROM items_g2 ORDER BY ref_id"
    core = core_with_session([other, own], before, tables=["items_g2"], columns=["ref_id"])
    entry = recheck(core, before, after)
    assert entry["outcome"] == "annotated" and entry["queries_replayed"] == 1
    assert "unchanged" in entry["verification"]


def test_the_facts_own_column_now_null_is_still_dropped(tmp_path):
    """The F11 case: fdbk_g3.ts is NULL after the change; the replay of its query shows it."""

    def make(path, nulled):
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE fdbk_g3 (ref_id INTEGER, ts TEXT)")
        ts = None if nulled else "2020-01-01"
        conn.executemany("INSERT INTO fdbk_g3 VALUES (?, ?)", [(1, ts), (2, ts)])
        if nulled:
            conn.execute("ALTER TABLE fdbk_g3 ADD COLUMN review_year INTEGER")
        conn.commit()
        conn.close()
        return path

    before, after = make(tmp_path / "a.db", False), make(tmp_path / "b.db", True)
    sql = "SELECT ts, COUNT(*) n FROM fdbk_g3 GROUP BY ts ORDER BY ts"
    core = core_with_session([sql], before, tables=["fdbk_g3"], columns=["ts"])
    entry = recheck(core, before, after)
    assert entry["outcome"] == "dropped" and entry["verification"] == "changed"


def test_snapshots_are_taken_only_at_the_start_and_after_a_notice(tmp_path):
    before = build_db(tmp_path / "a.db", after=False)
    after = build_db(tmp_path / "b.db", after=True)
    system, state = make_system(tmp_path, LogmemV2Memory)
    run_question(system, state, before, 1)
    run_question(system, state, before, 2)  # no notice: no snapshot
    run_question(system, state, after, 3, NOTICE)  # the notice: snapshot, diff against Question 1
    run_question(system, state, after, 4)
    side = system.memory.memory_side_queries
    assert sorted(side) == [1, 3]
    assert side[1]["schema"] == 4 and side[1]["replays"] == 0  # table list + 3 PRAGMAs
    assert side[3]["schema"] == 3 and side[3]["replays"] >= 1  # list + 2 PRAGMAs, then replays
    questions = system.get_run_artifacts()["questions"]
    assert [("memory_side_queries" in q) for q in questions] == [True, False, True, False]
    (check,) = system.memory.schema_checks
    assert check["question"] == 3 and check["diff"]["removed_tables"] == ["attrs_g3"]
