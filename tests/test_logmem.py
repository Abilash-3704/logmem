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


_NO_EXTRAS = {"extra_prompt": "", "extra_outputs": {}, "extra_fact_properties": {}}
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
    assert len(core.index.entries) == 2 and core.index.all()[0].tables == ["products"]
    names = {t.name for t in backend.requests[0].tools}
    assert {"recall", "search", "query", "describe"} <= names
    assert "products table exists" in system.memory.call("recall", {"query": "products"})
    assert "Index" in system.memory.call("recall", {})
    assert "turns" in system.memory.call("describe", {})
    system.reset()
    assert not system.memory.core.index.entries


def test_fact_sheet_and_logmem_background_steps_are_identical_apart_from_logmem_additions():
    base, lm = DEFAULT_BACKGROUND_CONFIG, logmem_background_config()
    assert lm.model == base.model == "luna"
    assert dataclasses.replace(lm, **_NO_EXTRAS) == base
    assert lm.instructions.startswith(base.instructions)
    base_props, lm_props = base.tool().parameters["properties"], lm.tool().parameters["properties"]
    assert set(lm_props) - set(base_props) == {"index_entry", "suspect_verdicts"}
    lm_fact = dict(lm_props["facts"]["items"]["properties"])
    assert lm_fact.pop("status")  # logmem adds the per-Fact status; nothing else differs
    assert lm_fact == base_props["facts"]["items"]["properties"]
    assert {k: v for k, v in lm_props.items() if k != "facts"} == {
        k: v for k, v in lm_props.items() if k not in base_props
    }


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


# ---- stale-Fact checks (Seam A: real SQLite before/after a renamed column) ----------------

OLD_FACT = {
    "claim": "products.name is the product name",
    "tables": ["products"],
    "columns": ["name"],
    "first_turn": 2,
    "last_turn": 3,
}
# The newer Session (sourced there) shows `name` is gone. It names the renamed column, as the
# real prompt asks, although `name` appears in no successful query of that Session.
STALE_UPDATE = {
    "id": 1,
    "claim": "products.name no longer exists (renamed)",
    "tables": ["products"],
    "columns": ["name"],
    "first_turn": 2,
    "last_turn": 3,
    "status": "stale",
}


class Agent:
    """Runs one fixed SQL per Question, then answers."""

    def __init__(self, sqls):
        self.sqls = sqls
        self.question = 0

    def rules(self):
        def run(s):
            return Call("run_sql", {"sql": self.sqls[self.question - 1]})

        return [
            Rule(lambda s: s.queries_so_far == 0, run),
            Rule(lambda s: True, lambda s: Call("answer", {"value": "ukulele"})),
        ]


def stale_system(tmp_path, memory_cls, config, session_two_sql, background_two, verdicts=None):
    """Question 1 teaches the Fact on the old database; Question 2 runs `session_two_sql` on
    the changed one and its Background Step sends `background_two`."""
    clock = ManualClock(auto_tick=0.01)
    agent = Agent(["SELECT name FROM products", session_two_sql])
    state = {"n": 0}
    extra = {"suspect_verdicts": verdicts} if verdicts else {}

    def background(s):
        state["n"] += 1
        if state["n"] == 1:
            return Call("submit_facts", {"facts": [OLD_FACT]})
        return Call("submit_facts", {"facts": background_two, **extra})

    backend = ScriptedBackend(
        clock, rules=agent.rules(), background_rules=[Rule(lambda s: True, background)]
    )
    guard = SpendingGuard(tmp_path / "ledger.json", 100.0)
    step = BackgroundStep(Provider(backend, LUNA, clock, guard), config)
    system = MemoryAgentSystem(
        memory_cls(step), Provider(backend, AGENT_MODEL, clock, guard), clock
    )
    before, after = make_db(tmp_path / "a.db", "name"), make_db(tmp_path / "b.db", "title")
    agent.question = 1
    run_question(system, before, 1)
    agent.question = 2
    run_question(system, after, 2)
    run_question(system, after, 3)  # the Background Step of Question 2 has run
    return system


DROP_1 = [{"id": 1, "verdict": "drop"}]
TRIGGERS = {  # trigger -> (session-two SQL, Background Step Facts, suspect verdicts)
    "query-error": ("SELECT name FROM products", [], DROP_1),
    "contradicting-session": ("SELECT title FROM products", [STALE_UPDATE], None),
}


def fact_ids(system):
    mem = system.memory
    return set((mem.core.facts if hasattr(mem, "core") else mem.facts).sheet.facts)


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_logmem_drops_the_stale_fact_on_each_trigger(tmp_path, trigger):
    sql, proposals, verdicts = TRIGGERS[trigger]
    system = stale_system(
        tmp_path, LogmemMemory, logmem_background_config(), sql, proposals, verdicts
    )
    assert fact_ids(system) == set()
    drop = system.memory.core.drops[0]
    assert drop["fact"] == 1 and drop["question"] == 2 and drop["claim"]
    expected = {"query-error": "error"}.get(trigger, "contradiction")
    assert drop["trigger"] == expected
    assert (drop["triggering_sql"] == sql) == (expected != "contradiction")
    diagnostics = system.get_run_artifacts()["fact_diagnostics"]
    assert diagnostics["drops"][0]["trigger"] == expected
    art = system.get_run_artifacts()["questions"]
    assert art[1]["stale_facts"]["dropped"] == [1] and art[1]["stale_facts"]["served_stale"] == [1]
    assert art[0]["stale_facts"] == {"suspect": [], "dropped": [], "served_stale": []}


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_fact_sheet_control_keeps_the_stale_fact_on_each_trigger(tmp_path, trigger):
    sql, proposals, _ = TRIGGERS[trigger]
    system = stale_system(tmp_path, FactSheetMemory, DEFAULT_BACKGROUND_CONFIG, sql, proposals)
    assert fact_ids(system) == {1}
    assert system.memory.facts.sheet.facts[1].status == "active"
    art = system.get_run_artifacts()["questions"][1]["stale_facts"]
    assert art["dropped"] == []
    # Measurement only: the agent was never told. Missing-table/column errors are still recorded.
    observed = trigger != "contradicting-session"
    assert art["suspect"] == ([1] if observed else [])
    assert art["served_stale"] == ([1] if observed else [])


def test_fact_sheet_never_shows_the_agent_a_stale_marker(tmp_path):
    system = stale_system(tmp_path, FactSheetMemory, DEFAULT_BACKGROUND_CONFIG,
                          "SELECT name FROM products", [STALE_UPDATE])  # fmt: skip
    assert "stale" not in system.memory.prompt_section().lower()
    assert "stale" not in system.memory.sheet.render().lower()


def test_fact_sheet_background_step_is_not_told_about_stale_marking():
    cfg = DEFAULT_BACKGROUND_CONFIG
    assert "stale" not in cfg.instructions.lower()
    fact_props = cfg.tool().parameters["properties"]["facts"]["items"]["properties"]
    assert "status" not in fact_props
    lm = logmem_background_config()
    assert "stale" in lm.instructions.lower()
    lm_props = lm.tool().parameters["properties"]["facts"]["items"]["properties"]
    assert lm_props["status"]["enum"] == ["active", "stale"]


def test_a_stale_status_sent_to_the_fact_sheet_anyway_is_ignored(tmp_path):
    sql = "SELECT title FROM products"
    system = stale_system(tmp_path, FactSheetMemory, DEFAULT_BACKGROUND_CONFIG, sql,
                          [{**STALE_UPDATE, "columns": [], "claim": "x"}])  # fmt: skip
    assert system.memory.facts.sheet.facts[1].status == "active"
    assert "(stale)" not in system.memory.sheet.render()


def test_failed_run_sql_result_carries_the_fallback_notice_in_logmem_only(tmp_path):
    for cls, cfg, expect in (
        (LogmemMemory, logmem_background_config(), True),
        (FactSheetMemory, DEFAULT_BACKGROUND_CONFIG, False),
    ):
        sub = tmp_path / cls.__name__
        sub.mkdir()
        system = stale_system(sub, cls, cfg, "SELECT name FROM products", [])
        seen = " ".join(
            m.content
            for r in system.provider.backend.requests
            for m in r.messages
            if m.role == "tool"
        )
        assert ("fall back to the Raw Log" in seen) is expect
        log = system.memory.core.log if expect else system.memory.raw.log
        raw = [t[2] for t in log.turns_of(2)]
        assert any("no such column" in t for t in raw)
        assert not any("fall back" in t for t in raw)  # the Raw Log stays verbatim


@pytest.mark.parametrize("verdicts", [[{"id": 1, "verdict": "confirm"}], None])
def test_suspect_fact_is_kept_unless_the_background_step_says_drop(tmp_path, verdicts):
    system = stale_system(
        tmp_path,
        LogmemMemory,
        logmem_background_config(),
        "SELECT name FROM products",
        [],
        verdicts=verdicts,
    )
    assert fact_ids(system) == {1}
    assert system.get_run_artifacts()["questions"][1]["stale_facts"]["suspect"] == [1]


def test_an_empty_result_alone_never_makes_a_fact_suspect(tmp_path):
    system = stale_system(
        tmp_path, LogmemMemory, logmem_background_config(),
        "SELECT * FROM products WHERE id = 99", [], DROP_1,
    )  # fmt: skip
    assert fact_ids(system) == {1}
    assert system.get_run_artifacts()["questions"][1]["stale_facts"]["suspect"] == []


def test_suspect_facts_are_hidden_with_a_fallback_notice_for_the_rest_of_the_session(mem):
    sid = add(mem, session("SELECT name FROM products"), "p", ["products"])
    mem.apply_facts(sid, [OLD_FACT])
    mem.start_session()
    assert "products.name" in mem.recall("name").render()
    assert mem.observe_query("SELECT name FROM products", "ERROR: no such column: name") == [1]
    out = mem.recall("name").render()
    assert "products.name" not in out and "Raw Log" in out and "fall back" in out
    assert "fall back" in mem.recall("").render()
    mem.start_session()  # a new Session starts clean
    assert not mem.suspects


def test_unrelated_queries_and_good_results_make_nothing_suspect(mem):
    sid = add(mem, session("SELECT name FROM products"), "p", ["products"])
    mem.apply_facts(sid, [OLD_FACT])
    assert mem.observe_query("SELECT name FROM products", "[('ukulele',)]") == []
    assert mem.observe_query("SELECT * FROM users", "(no results)") == []
    assert mem.observe_query("SELECT * FROM products", "(no results)") == []  # empty: never


def test_schema_change_notice_gets_no_special_handling(tmp_path):
    system = stale_system(tmp_path, LogmemMemory, logmem_background_config(),
                          "SELECT title FROM products", [])  # fmt: skip
    notice = "NOTICE: The live database schema or contents may have changed.\n\n"
    before = set(system.memory.core.suspects)
    system.respond(
        __import__("src.interface", fromlist=["Query"]).Query(
            notice + "Question 4/40\n\nq",
            system.memory.__class__
            and __import__(
                "src.tasks.database_exploration.task", fromlist=["DatabaseAction"]
            ).DatabaseAction,
            instance_id="4",
            instance_index=3,
        )
    )
    assert set(system.memory.core.suspects) == before == set()


def test_fact_sheet_and_logmem_configs_differ_only_by_the_logmem_additions_incl_fact_fields():
    base, lm = DEFAULT_BACKGROUND_CONFIG, logmem_background_config()
    plain = dataclasses.replace(lm, extra_prompt="", extra_outputs={}, extra_fact_properties={})
    assert plain == base


def test_a_name_only_in_a_result_does_not_count_and_error_words_in_rows_are_not_failures(mem):
    from logmem.facts import Fact, Source, check_fact, queries_of

    turns = [
        Turn("user", "Question 1/40", "t"),
        Turn("assistant", "QUERY: SELECT note FROM log", "t"),
        Turn(
            "user", "Query result (1/15, 14 remaining):\nnote\n('error: none, no such thing',)", "t"
        ),
        Turn("assistant", "QUERY: SELECT x FROM bad", "t"),
        Turn("user", "Query result (2/15, 13 remaining):\nERROR: no such table: bad", "t"),
    ]
    sid = mem.add_session(1, turns, "t", "t")
    assert [r is not None for _, r in queries_of(turns)] == [True, False]
    ok = Fact(1, "c", ["log"], ["note"], Source(sid, 1, 3))
    assert check_fact(ok, mem.log) is None
    only_in_result = Fact(2, "c", ["log"], ["thing"], Source(sid, 1, 3))
    assert "thing" in (check_fact(only_in_result, mem.log) or "")
    assert check_fact(only_in_result, mem.log, check_names=False) is None
    assert mem.observe_query("SELECT note FROM log", "('error: none',)") == []
    assert mem.observe_query("SELECT x FROM log", "Query result (1/15):\nERROR: boom") == []
