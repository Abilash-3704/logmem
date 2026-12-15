import pytest

from logmem_study.rawlog import RawLog, Turn


@pytest.fixture
def log(tmp_path):
    raw = RawLog(tmp_path / "raw.db")
    raw.add_session(
        1,
        [
            Turn("user", "Question 1/40 How many reviews mention battery?", "t1"),
            Turn("assistant", "QUERY: SELECT count(*) FROM product_reviews", "t2"),
            Turn("tool_result", "SQL error: no such table: product_reviews", "t3"),
        ],
        "t1",
        "t3",
    )
    raw.add_session(
        2, [Turn("user", "Question 2/40 Which brand sells ukuleles?", "t4")], "t4", "t4"
    )
    yield raw
    raw.close()


def test_list_shows_sessions_newest_first(log):
    lines = log.list_sessions().splitlines()
    assert lines[0].startswith("session 2") and lines[1].startswith("session 1")


def test_list_on_empty_log(tmp_path):
    assert "No Sessions" in RawLog(tmp_path / "e.db").list_sessions()


def test_search_finds_identifiers_and_words(log):
    assert "session 1" in log.search("product_reviews")
    assert "session 2" in log.search("ukuleles")
    assert log.search("zebra") == "No matches."


def test_search_survives_odd_syntax(log):
    assert "session 1" in log.search('battery" AND (NOT')


def test_read_returns_every_turn_including_errors(log):
    text = log.read(1)
    assert "SQL error: no such table" in text and text.count("\n") == 2
    assert log.read(99) == "No Session 99."


def test_query_reads_sessions_and_turns(log):
    out = log.query("SELECT session_id, count(*) AS n FROM turns GROUP BY session_id")
    assert out.splitlines()[0] == "session_id | n"
    assert "1 | 3" in out


def test_query_errors_and_empty_results_are_text(log):
    assert log.query("SELECT * FROM nope").startswith("SQL error")
    assert log.query("SELECT * FROM turns WHERE id < 0") == "(no rows)"


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO sessions(started_at, ended_at, turn_count) VALUES ('a','b',0)",
        "UPDATE turns SET content = 'x'",
        "DELETE FROM turns",
        "DROP TABLE turns",
        "CREATE TABLE t(x)",
        "ATTACH DATABASE ':memory:' AS other",
        "PRAGMA user_version = 7",
        "PRAGMA journal_mode = DELETE",
        "SELECT load_extension('nonexistent')",
        "INSERT INTO turns_fts(turns_fts) VALUES ('delete-all')",
    ],
)
def test_query_refuses_writes_attach_write_pragmas_and_extensions(log, sql):
    out = log.query(sql)
    assert out.startswith("SQL error")
    assert log.query("SELECT count(*) FROM turns") == "count(*)\n4"


def test_read_pragmas_are_allowed(log):
    assert "content" in log.query("PRAGMA table_info(turns)")
