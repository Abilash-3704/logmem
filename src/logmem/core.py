"""The logmem core: add a finished Session, render the Fact Sheet for a new one, and the four
tools `recall`, `search`, `query` and `describe`. The MCP server and hooks wrap this.

Imports nothing from the study code. The Background Step (the model call that proposes Facts
and the Index summary) is the caller's job: it passes the proposals to `apply_facts` and
`add_index_entry`.
"""

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from logmem import schema
from logmem.facts import MAX_FACTS, MAX_TOKENS, Fact, FactStore, queries_of
from logmem.index import Index, IndexEntry, TextMatcher
from logmem.rawlog import RawLog, Turn

MISS_HINT = (
    "Nothing matched in the Fact Sheet or Index. Try `search` for full-text search of the Raw Log."
)
MAX_RESULTS = 10
FALLBACK_NOTICE = (
    "WARNING: a query just failed because a table or column it names does not exist, so the "
    "Facts that name that table or column are suspect and hidden for the rest of this Session. "
    "Do not rely on them or on Index entries about it: fall back to the Raw Log (`search`, "
    "`query`) and check the live database."
)


@dataclass
class RecallResult:
    facts: list[Fact] = field(default_factory=list)
    entries: list[IndexEntry] = field(default_factory=list)
    hint: str = ""
    notice: str = ""  # stale-Fact warning, shown with any result

    @property
    def empty(self) -> bool:
        return not self.facts and not self.entries

    def render(self) -> str:
        if self.empty:
            return "\n\n".join(p for p in (self.notice, self.hint) if p)
        parts = [self.notice] if self.notice else []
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
        """Stale-Fact checks are always on here: a "no such table / column" query error makes the
        Facts naming that object suspect for the rest of the Session (`observe_query`), and
        `apply_facts` drops contradicted Facts and resolves the suspect ones.

        `directory` holds the Raw Log; by default a fresh temporary one, removed on close."""
        self._own_dir = directory is None
        self._given_dir = directory
        self.facts = FactStore(max_facts, max_tokens)
        self.suspects: dict[int, str] = {}  # Fact id -> trigger ("error" or "empty")
        self.suspect_queries: dict[int, str] = {}  # Fact id -> the SQL that made it suspect
        # Every dropped Fact, with what it said and why it went (kept for diagnostics).
        self.drops: list[dict[str, Any]] = []
        self.schema_checks: list[dict[str, Any]] = []  # one per `recheck_schema` call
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
        self.suspects.clear()
        self.suspect_queries.clear()
        self.drops.clear()
        self.schema_checks.clear()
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
        self,
        session_id: int,
        proposals: list[dict[str, Any]],
        max_claim_chars: int = 300,
        verdicts: dict[int, str] | None = None,
        question_number: int | None = None,
    ) -> dict[str, Any]:
        """The Background Step's end. Adds the proposed Facts, then:
        - drops Facts the step marked stale (contradicted by this newer Session);
        - resolves each suspect Fact: only an explicit `verdicts[id]` "drop" drops it; "confirm", no
          verdict, and a suspect the step refreshed (re-proposed as active) all keep it.
        Returns the Session's stale-Fact report (also kept in `facts.stale_reports`)."""
        before = dict(self.facts.sheet.facts)
        self.facts.apply(proposals, session_id, self.log, max_claim_chars)
        suspect = sorted(self.suspects)
        dropped: list[int] = []
        for fact_id, fact in list(self.facts.sheet.facts.items()):
            if fact.status == "stale":
                self._drop(fact_id, session_id, question_number, "contradiction", "stale status")
                dropped.append(fact_id)
        for fact_id, trigger in list(self.suspects.items()):
            fact = self.facts.sheet.facts.get(fact_id)
            if fact is None:
                continue
            refreshed = before.get(fact_id) is not fact
            if refreshed or (verdicts or {}).get(fact_id) != "drop":
                continue  # kept unless the step says this Session shows it is wrong
            verdict = (verdicts or {}).get(fact_id)
            self._drop(
                fact_id,
                session_id,
                question_number,
                trigger,
                f"suspect ({trigger}), step verdict: {verdict or 'none'}",
                self.suspect_queries.get(fact_id),
            )
            dropped.append(fact_id)
        self.suspects.clear()
        self.suspect_queries.clear()
        return self.facts.close_session(session_id, question_number, suspect, dropped)

    def _drop(
        self,
        fact_id: int,
        session_id: int,
        question_number: int | None,
        trigger: str,
        reason: str,
        triggering_sql: str | None = None,
    ) -> None:
        fact = self.facts.sheet.facts.pop(fact_id)
        self.drops.append(
            {
                "fact": fact_id,
                "session": session_id,
                "question": question_number,
                "trigger": trigger,  # "error", "empty" or "contradiction"
                "reason": reason,
                "claim": fact.claim,
                "tables": fact.tables,
                "columns": fact.columns,
                "triggering_sql": triggering_sql,
            }
        )

    def observe_query(self, sql: str, result: str) -> list[int]:
        """The agent ran `sql` against the live database and got `result`. If that was a "no such
        table / column" error, the active Facts naming that missing object become suspect (hidden
        from `recall` for the rest of the Session). Other errors and empty results change
        nothing. Returns the new suspects."""
        new = [i for i in self.facts.facts_affected(sql, result) if i not in self.suspects]
        for fact_id in new:
            self.suspects[fact_id] = "error"
            self.suspect_queries[fact_id] = sql
        return new

    def recheck_schema(
        self, change: "schema.SchemaDiff", db_path: str, question_number: int | None
    ) -> dict[str, Any]:
        """The schema changed: check every Fact naming an affected table, before the next Session.
        - names a table or column that is gone: dropped;
        - a supporting query, re-run on the live database, fails because a table or column is
          missing, or returns other rows (compared as a multiset): dropped;
        - otherwise kept, with a note naming what changed in its tables (a column that still
          exists can have been superseded, e.g. a new `prc_v2` next to `prc`; no check can tell
          that apart from a column that is still right).
        A supporting query that cannot be compared with confidence (a timeout or other error, a
        LIMIT without ORDER BY, a truncated or unparseable original result) is unverifiable: it
        never drops a Fact, and the reason is recorded. Facts on unaffected tables are "kept".
        Returns the report (also in `schema_checks`); `queries_replayed` counts memory-side
        queries."""
        affected = change.affected_tables
        session_id = self.log.session_count()
        facts, replays = [], 0
        for fact_id, fact in list(self.facts.sheet.facts.items()):
            named = _named_tables(fact) & affected
            if not named:
                facts.append({"fact": fact_id, "outcome": "kept", "reason": "no affected table"})
                continue
            outcome, reason, verification, replayed = self._check_fact(fact, change, named, db_path)
            replays += replayed
            if outcome == "dropped":
                self._drop(fact_id, session_id, question_number, "schema_change", reason)
            else:
                fact.note = reason
            facts.append(
                {
                    "fact": fact_id,
                    "outcome": outcome,
                    "reason": reason,
                    "verification": verification,
                    "queries_replayed": replayed,
                    "claim": fact.claim,
                }
            )
        report = {
            "question": question_number,
            "diff": change.to_dict(),
            "facts": facts,
            "queries_replayed": replays,
        }
        self.schema_checks.append(report)
        return report

    def _check_fact(
        self, fact: Fact, change: "schema.SchemaDiff", named: set[str], db_path: str
    ) -> tuple[str, str, str, int]:
        """(outcome, reason or note, what the replay showed, queries replayed)."""
        for table in sorted(named):
            if table in change.removed_tables:
                return "dropped", f"table {table} no longer exists", "not replayed", 0
            gone = {c.rsplit(".", 1)[-1].lower() for c in fact.columns}
            if lost := sorted(gone & set(change.removed_columns.get(table, []))):
                return "dropped", f"column {table}.{lost[0]} no longer exists", "not replayed", 0
        source = fact.source
        turns = [
            t
            for t in self.log.turns_of(source.session_id)
            if source.first_turn <= t[0] <= source.last_turn
        ]
        own = {c.rsplit(".", 1)[-1].lower() for c in fact.columns}
        replayed, verified, unverifiable = 0, 0, []
        for sql, result in queries_of(turns):
            # Only a query on an affected table that uses one of the Fact's own columns supports
            # it; a query about the schema itself changes with the schema and proves nothing.
            if not result or schema.is_introspection(sql):
                continue
            used = words_in(sql)
            if not (used & named and used & own):
                continue
            parsed = schema.parse_table(result)
            if parsed.rows is None or parsed.problem:
                unverifiable.append(parsed.problem)
                continue
            if schema.limit_without_order(sql):
                unverifiable.append("LIMIT without ORDER BY")
                continue
            again = schema.replay(sql, db_path)
            replayed += 1
            if again.status == "missing":
                return (
                    "dropped",
                    f"its supporting query now fails: {again.detail}",
                    "missing",
                    replayed,
                )
            if again.status != "ok":
                unverifiable.append(f"replay {again.status}: {again.detail}")
            elif not schema.same_rows(again.rows, parsed.rows):
                return (
                    "dropped",
                    "its supporting query now returns different rows",
                    "changed",
                    replayed,
                )
            else:
                verified += 1
        if verified and not unverifiable:
            verification = f"{verified} supporting query(ies) unchanged"
        elif unverifiable:
            verification = "unverifiable: " + "; ".join(sorted(set(unverifiable)))
        else:
            verification = "no supporting query using its columns on an affected table"
        return "annotated", _change_note(change, named), verification, replayed

    def suspect_facts(self) -> list[Fact]:
        return [self.facts.sheet.facts[i] for i in self.suspects if i in self.facts.sheet.facts]

    def render_sheet(self) -> str:
        """The Fact Sheet as the Background Step sees it, suspect Facts flagged."""
        lines = []
        for fact in self.facts.sheet.facts.values():
            line = fact.render()
            if fact.id in self.suspects:
                line = f"{line} (SUSPECT: a query on it {_TRIGGER_TEXT[self.suspects[fact.id]]})"
            lines.append(line)
        return "\n".join(lines)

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
        self.suspects.clear()
        self.suspect_queries.clear()
        return self.facts.start_session()

    # ---- the four tools ---------------------------------------------------------------

    def recall(self, query: str = "") -> RecallResult:
        notice = FALLBACK_NOTICE if self.suspects else ""
        if not query.strip():
            return RecallResult(entries=self.index.all(), notice=notice)
        matcher = TextMatcher()
        try:
            for fact in self.facts.sheet.facts.values():
                if fact.id in self.suspects:
                    continue  # hidden for the rest of the Session
                matcher.add(fact.id, " ".join([fact.claim, *fact.tables, *fact.columns]))
            counts = matcher.matches(query)
        finally:
            matcher.close()
        facts = sorted(
            (self.facts.sheet.facts[i] for i in counts), key=lambda f: (-counts[f.id], -f.id)
        )[:MAX_RESULTS]
        entries = self.index.search(query, MAX_RESULTS)
        self.facts.served |= {f.id for f in facts}
        result = RecallResult(facts, entries, notice=notice)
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


_TRIGGER_TEXT = {"error": "failed on a missing table or column"}


def _named_tables(fact: Fact) -> set[str]:
    qualified = {c.rsplit(".", 1)[0].lower() for c in fact.columns if "." in c}
    return {t.lower() for t in fact.tables} | qualified


def words_in(sql: str) -> set[str]:
    return {w.lower() for w in re.findall(r"\w+", sql)}


def _change_note(change: "schema.SchemaDiff", named: set[str]) -> str:
    parts = []
    for table in sorted(named):
        if added := change.added_columns.get(table):
            parts.append(f"{table} gained column(s) {', '.join(added)}")
        if retyped := change.retyped_columns.get(table):
            parts.append(f"{table} changed type of {', '.join(retyped)}")
    return (
        "schema changed since this was recorded: "
        + "; ".join(parts)
        + ". Verify before relying on it."
    )


def _strings(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []
