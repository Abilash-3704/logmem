"""The Raw Log: every Session stored verbatim in SQLite, searchable with FTS5.

Written from scratch (ADR 0001). Four operations: list, search (full-text), read (one
Session) and query (read-only SQL). Tool failures are returned as text, never raised, so a
miss or a SQL error never breaks the agent's loop.
"""

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

MAX_ROWS = 50
MAX_CHARS = 6000

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    question_number INTEGER,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    turn_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    seq INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id, seq);
CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts
    USING fts5(content, tokenize="unicode61 tokenchars '_'");
"""

# PRAGMAs that only read. Anything else (user_version=, journal_mode=, ...) is refused.
_READ_PRAGMAS = {
    "table_info",
    "table_xinfo",
    "table_list",
    "index_list",
    "index_info",
    "index_xinfo",
    "foreign_key_list",
    "database_list",
    "data_version",
    "collation_list",
    "function_list",
    "module_list",
}
_DENIED_FUNCTIONS = {"load_extension"}


@dataclass(frozen=True)
class Turn:
    role: str  # user, assistant, tool_call or tool_result
    content: str
    timestamp: str


def _authorizer(action: int, arg1: str | None, arg2: str | None, db: str | None, src: str | None):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        return (
            sqlite3.SQLITE_DENY if (arg2 or "").lower() in _DENIED_FUNCTIONS else sqlite3.SQLITE_OK
        )
    if action == sqlite3.SQLITE_PRAGMA:
        return sqlite3.SQLITE_OK if (arg1 or "").lower() in _READ_PRAGMAS else sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_DENY  # writes, ATTACH/DETACH, transactions, DDL, everything else


class RawLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._writer = sqlite3.connect(self.path)
        self._writer.executescript(SCHEMA)
        self._writer.commit()
        self._reader = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        self._reader.execute("PRAGMA query_only = ON")
        self._reader.set_authorizer(_authorizer)

    def close(self) -> None:
        self._reader.close()
        self._writer.close()

    def add_session(
        self, question_number: int | None, turns: list[Turn], started_at: str, ended_at: str
    ) -> int:
        with self._writer:
            cursor = self._writer.execute(
                "INSERT INTO sessions(question_number, started_at, ended_at, turn_count)"
                " VALUES (?, ?, ?, ?)",
                (question_number, started_at, ended_at, len(turns)),
            )
            session_id = cursor.lastrowid
            for seq, turn in enumerate(turns, start=1):
                row = self._writer.execute(
                    "INSERT INTO turns(session_id, seq, role, content, timestamp)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (session_id, seq, turn.role, turn.content, turn.timestamp),
                )
                self._writer.execute(
                    "INSERT INTO turns_fts(rowid, content) VALUES (?, ?)",
                    (row.lastrowid, turn.content),
                )
        assert session_id is not None
        return session_id

    def turns_of(self, session_id: int) -> list[tuple[int, str, str]]:
        """(seq, role, content) of every turn of one Session; empty if there is no such Session."""
        return self._reader.execute(
            "SELECT seq, role, content FROM turns WHERE session_id = ? ORDER BY seq",
            (session_id,),
        ).fetchall()

    def session_count(self) -> int:
        return self._reader.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]

    def layout(self) -> str:
        """The CREATE statements of the Raw Log's tables (without FTS internals)."""
        rows = self._reader.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND sql IS NOT NULL"
            " AND name NOT LIKE 'turns_fts_%' ORDER BY rowid"
        ).fetchall()
        return "\n".join(f"{sql};" for (sql,) in rows)

    # The four tools -------------------------------------------------------------------

    def list_sessions(self, limit: int = 20) -> str:
        rows = self._reader.execute(
            "SELECT s.id, s.question_number, s.turn_count,"
            " (SELECT substr(content, 1, 100) FROM turns t WHERE t.session_id = s.id"
            "  ORDER BY seq LIMIT 1)"
            " FROM sessions s ORDER BY s.id DESC LIMIT ?",
            (max(1, min(int(limit), MAX_ROWS)),),
        ).fetchall()
        if not rows:
            return "No Sessions recorded yet."
        return "\n".join(
            f"session {sid} | question {q} | {n} turns | {first!r}" for sid, q, n, first in rows
        )

    def search(self, query: str, limit: int = 10) -> str:
        words = re.findall(r"\w+", query)
        if not words:
            return "Empty search query."
        match = " OR ".join(f'"{w}"' for w in words)
        try:
            rows = self._reader.execute(
                "SELECT t.session_id, t.seq, t.role,"
                " snippet(turns_fts, 0, '[', ']', '...', 24)"
                " FROM turns_fts JOIN turns t ON t.id = turns_fts.rowid"
                " WHERE turns_fts MATCH ? ORDER BY bm25(turns_fts) LIMIT ?",
                (match, max(1, min(int(limit), MAX_ROWS))),
            ).fetchall()
        except sqlite3.Error as exc:
            return f"Search error: {exc}"
        if not rows:
            return "No matches."
        return _truncate("\n".join(f"session {s} turn {q} ({r}): {text}" for s, q, r, text in rows))

    def read(self, session_id: int) -> str:
        try:
            rows = self._reader.execute(
                "SELECT seq, role, content FROM turns WHERE session_id = ? ORDER BY seq",
                (int(session_id),),
            ).fetchall()
        except (sqlite3.Error, ValueError) as exc:
            return f"Read error: {exc}"
        if not rows:
            return f"No Session {session_id}."
        return _truncate("\n".join(f"[{seq}] {role}: {content}" for seq, role, content in rows))

    def query(self, sql: str) -> str:
        """Run read-only SQL over `sessions` and `turns`."""
        try:
            cursor = self._reader.execute(sql)
            rows = cursor.fetchmany(MAX_ROWS + 1)
            header = [d[0] for d in cursor.description or []]
        except sqlite3.Error as exc:
            return f"SQL error: {exc}"
        if not rows:
            return "(no rows)"
        shown = rows[:MAX_ROWS]
        lines = [" | ".join(header), *(" | ".join(str(v) for v in row) for row in shown)]
        if len(rows) > MAX_ROWS:
            lines.append(f"(truncated to the first {MAX_ROWS} rows)")
        return _truncate("\n".join(lines))


def _truncate(text: str) -> str:
    if len(text) <= MAX_CHARS:
        return text
    return text[:MAX_CHARS] + f"\n(truncated at {MAX_CHARS} characters)"
