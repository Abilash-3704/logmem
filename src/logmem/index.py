"""The Index: one short entry per Session, pointing into the Raw Log. Pointers, not content.

Search is full-text with OR matching and Porter stemming (SQLite FTS5), so "reviewed" finds
"reviews". Entries are ranked by how many of the query's words they match; ties go to the
newest Session, with no knowledge of any Schema Change. An entry whose SQL errored is stale.
"""

import re
import sqlite3
from dataclasses import dataclass, field

from logmem.facts import session_queries
from logmem.rawlog import Turn

MAX_SUMMARY_LINES = 3
MAX_SUMMARY_CHARS = 300  # in total, across the lines
MAX_SHOWN_QUERIES = 5
MAX_SHOWN_SQL_CHARS = 200


@dataclass
class IndexEntry:
    id: int
    session_id: int  # pointer: the Session in the Raw Log
    question_number: int | None
    last_turn: int  # the pointer covers turns 1..last_turn
    summary: str  # up to 3 lines
    tables: list[str]
    columns: list[str]
    queries: list[tuple[str, bool]]  # (sql, errored)

    @property
    def stale(self) -> bool:
        return any(errored for _, errored in self.queries)

    def search_text(self) -> str:
        sql = " ".join(s for s, _ in self.queries)
        return " ".join([self.summary, *self.tables, *self.columns, sql])

    def render(self) -> str:
        flag = " (stale: SQL errored)" if self.stale else ""
        lines = [
            f"- I{self.id}{flag}: {self.summary.replace(chr(10), ' / ')}",
            f"  pointer: session {self.session_id} turns 1-{self.last_turn}",
        ]
        if self.tables:
            lines.append("  tables: " + ", ".join(self.tables))
        if self.columns:
            lines.append("  columns: " + ", ".join(self.columns))
        for sql, errored in self.queries[:MAX_SHOWN_QUERIES]:
            shown = sql if len(sql) <= MAX_SHOWN_SQL_CHARS else sql[:MAX_SHOWN_SQL_CHARS] + "..."
            lines.append(f"  sql{' (ERRORED)' if errored else ''}: {shown}")
        if len(self.queries) > MAX_SHOWN_QUERIES:
            lines.append(f"  (+{len(self.queries) - MAX_SHOWN_QUERIES} more queries)")
        return "\n".join(lines)


def search_terms(query: str) -> list[str]:
    seen: dict[str, None] = {}
    for word in re.findall(r"\w+", query.lower()):
        seen.setdefault(word)
    return list(seen)


class TextMatcher:
    """In-memory FTS5 over short documents: how many distinct query words each one matches."""

    def __init__(self) -> None:
        self._db = sqlite3.connect(":memory:")
        self._db.execute(
            "CREATE VIRTUAL TABLE docs USING fts5("
            "text, tokenize=\"porter unicode61 tokenchars '_'\")"
        )

    def add(self, doc_id: int, text: str) -> None:
        self._db.execute("INSERT INTO docs(rowid, text) VALUES (?, ?)", (doc_id, text))

    def matches(self, query: str) -> dict[int, int]:
        counts: dict[int, int] = {}
        for term in search_terms(query):
            for (doc_id,) in self._db.execute(
                "SELECT rowid FROM docs WHERE docs MATCH ?", (f'"{term}"',)
            ):
                counts[doc_id] = counts.get(doc_id, 0) + 1
        return counts

    def close(self) -> None:
        self._db.close()


@dataclass
class Index:
    entries: dict[int, IndexEntry] = field(default_factory=dict)
    _matcher: TextMatcher = field(default_factory=TextMatcher, repr=False)

    def add(
        self,
        session_id: int,
        question_number: int | None,
        turns: list[Turn],
        summary: str = "",
        tables: list[str] | None = None,
        columns: list[str] | None = None,
    ) -> IndexEntry:
        """Write the entry for one finished Session. The SQL run and whether each query
        errored come from the Session itself; the summary, tables and columns are proposals
        (the model's), kept only when the Session's SQL mentions them."""
        queries = session_queries(turns)
        sql_words = {w.lower() for sql, _ in queries for w in re.findall(r"\w+", sql)}
        entry = IndexEntry(
            id=len(self.entries) + 1,
            session_id=session_id,
            question_number=question_number,
            last_turn=len(turns),
            summary=_clip_summary(summary) or _fallback_summary(question_number, turns),
            tables=[t for t in dict.fromkeys(tables or []) if t.lower() in sql_words],
            columns=[
                c for c in dict.fromkeys(columns or []) if c.rsplit(".", 1)[-1].lower() in sql_words
            ],
            queries=queries,
        )
        self.entries[entry.id] = entry
        self._matcher.add(entry.id, entry.search_text())
        return entry

    def search(self, query: str, limit: int = 10) -> list[IndexEntry]:
        """Entries matching any query word: most words matched first, then newest first."""
        counts = self._matcher.matches(query)
        ranked = sorted(counts, key=lambda i: (-counts[i], -self.entries[i].session_id, -i))
        return [self.entries[i] for i in ranked[:limit]]

    def all(self) -> list[IndexEntry]:
        """Every entry, newest first."""
        return sorted(self.entries.values(), key=lambda e: (-e.session_id, -e.id))

    def close(self) -> None:
        self._matcher.close()


def _clip_summary(summary: str) -> str:
    lines = [ln.strip() for ln in str(summary).splitlines() if ln.strip()]
    return "\n".join(lines[:MAX_SUMMARY_LINES])[:MAX_SUMMARY_CHARS]


def _fallback_summary(question_number: int | None, turns: list[Turn]) -> str:
    first = next((t.content for t in turns if t.role == "user"), "")
    first = " ".join(first.split())[:120]
    return f"Session on Question {question_number}: {first}"
