"""The logmem core: add a finished Session, render the Fact Sheet for a new one, and the four
tools `recall`, `search`, `query` and `describe`. The MCP server and hooks wrap this.

Imports nothing from the study code. The Background Step (the model call that proposes Facts
and the Index summary) is the caller's job: it passes the proposals to `apply_facts` and
`add_index_entry`.
"""

import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from logmem.facts import MAX_FACTS, MAX_TOKENS, Fact, FactStore
from logmem.index import Index, IndexEntry, TextMatcher
from logmem.rawlog import RawLog, Turn

MISS_HINT = (
    "Nothing matched in the Fact Sheet or Index. Try `search` for full-text search of the Raw Log."
)
MAX_RESULTS = 10


@dataclass
class RecallResult:
    facts: list[Fact] = field(default_factory=list)
    entries: list[IndexEntry] = field(default_factory=list)
    hint: str = ""

    @property
    def empty(self) -> bool:
        return not self.facts and not self.entries

    def render(self) -> str:
        if self.empty:
            return self.hint
        parts = []
        if self.facts:
            parts.append("Facts:\n" + "\n".join(f.render() for f in self.facts))
        if self.entries:
            parts.append(
                "Index (pointers into the Raw Log; read them with `query` or `search`):\n"
                + "\n".join(e.render() for e in self.entries)
            )
        return "\n\n".join(parts)


class Logmem:
    def __init__(
        self,
        directory: Path | None = None,
        max_facts: int = MAX_FACTS,
        max_tokens: int = MAX_TOKENS,
    ) -> None:
        """`directory` holds the Raw Log; by default a fresh temporary one, removed on close."""
        self._own_dir = directory is None
        self._given_dir = directory
        self.facts = FactStore(max_facts, max_tokens)
        self._open()

    def _open(self) -> None:
        self._dir = self._given_dir or Path(tempfile.mkdtemp(prefix="logmem-"))
        self._dir.mkdir(parents=True, exist_ok=True)
        self.log = RawLog(self._dir / "raw.db")
        self.index = Index()

    def close(self) -> None:
        self.log.close()
        self.index.close()
        if self._own_dir:
            shutil.rmtree(self._dir, ignore_errors=True)

    def reset(self) -> None:
        """Back to empty: a new Raw Log file, no Facts, no Index."""
        self.close()
        if self._given_dir is not None:
            (self._dir / "raw.db").unlink(missing_ok=True)
        self.facts.reset()
        self._open()

    # ---- entry points -----------------------------------------------------------------

    def add_session(
        self, question_number: int | None, turns: list[Turn], started_at: str, ended_at: str
    ) -> int:
        """Store a finished Session verbatim in the Raw Log; returns its id."""
        session_id = self.log.add_session(question_number, turns, started_at, ended_at)
        self.facts.mark_used(turns)
        return session_id

    def apply_facts(
        self, session_id: int, proposals: list[dict[str, Any]], max_claim_chars: int = 300
    ) -> None:
        self.facts.apply(proposals, session_id, self.log, max_claim_chars)

    def add_index_entry(
        self, session_id: int, question_number: int | None, turns: list[Turn], proposal: Any = None
    ) -> IndexEntry:
        """Write the Session's one Index entry. `proposal` is the model's {summary, tables,
        columns} (anything malformed is ignored; the entry is written regardless)."""
        p = proposal if isinstance(proposal, dict) else {}
        return self.index.add(
            session_id,
            question_number,
            turns,
            summary=str(p.get("summary") or ""),
            tables=_strings(p.get("tables")),
            columns=_strings(p.get("columns")),
        )

    def start_session(self) -> str:
        """The Fact Sheet text to load at the start of a new Session."""
        return self.facts.start_session()

    # ---- the four tools ---------------------------------------------------------------

    def recall(self, query: str = "") -> RecallResult:
        if not query.strip():
            return RecallResult(entries=self.index.all())
        matcher = TextMatcher()
        try:
            for fact in self.facts.sheet.facts.values():
                matcher.add(fact.id, " ".join([fact.claim, *fact.tables, *fact.columns]))
            counts = matcher.matches(query)
        finally:
            matcher.close()
        facts = sorted(
            (self.facts.sheet.facts[i] for i in counts), key=lambda f: (-counts[f.id], -f.id)
        )[:MAX_RESULTS]
        entries = self.index.search(query, MAX_RESULTS)
        result = RecallResult(facts, entries)
        if result.empty:
            result.hint = MISS_HINT
        return result

    def search(self, query: str) -> str:
        return self.log.search(query)

    def query(self, sql: str) -> str:
        return self.log.query(sql)

    def describe(self) -> str:
        facts = list(self.facts.sheet.facts.values())
        stale = sum(f.status == "stale" for f in facts)
        sheet = self.facts.sheet
        return (
            "Raw Log tables (read-only SQL via `query`):\n"
            f"{self.log.layout()}\n\n"
            "Fact Sheet: "
            f"{len(facts)} Facts ({stale} stale), ~{sheet.tokens()} of {sheet.max_tokens} tokens, "
            f"cap {sheet.max_facts} Facts.\n"
            f"Index: {len(self.index.entries)} entries. "
            f"Raw Log: {self.log.session_count()} Sessions."
        )


def _strings(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []
