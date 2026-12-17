"""Facts and the Fact Sheet: small, checked, size-capped claims linked into the Raw Log.

Part of the standalone logmem package: nothing here imports study code.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from logmem.rawlog import RawLog, Turn

MAX_FACTS = 40
MAX_TOKENS = 1500
# A failed query's result *starts* with one of these (upstream: "ERROR: ..."; the test harness:
# "SQL error: ..."). Anchored, so a legitimate row that merely contains "error:" is not a failure.
_ERROR_PREFIXES = ("error:", "sql error")
_EMPTY_RESULTS = {"", "[]", "()", "(no results)", "(no rows)", "no results", "none"}
_HEADER = re.compile(r"\AQuery result \([^)]*\):\s*\n?")


def result_body(result: str) -> str:
    """The result text without the harness's "Query result (n/budget):" header line."""
    return _HEADER.sub("", result, count=1).strip()


def classify_result(result: str) -> str | None:
    """ "error" or "empty" for a query result that should make Facts suspect, else None."""
    body = result_body(result).lower()
    if body.startswith(_ERROR_PREFIXES):
        return "error"
    return "empty" if body in _EMPTY_RESULTS else None


def estimate_tokens(text: str) -> int:
    """Rough token count (about 4 characters each); the cap is on this estimate."""
    return -(-len(text) // 4)


@dataclass(frozen=True)
class Source:
    session_id: int  # Raw Log Session id
    first_turn: int  # inclusive, Raw Log turn numbers (seq)
    last_turn: int


@dataclass
class Fact:
    id: int
    claim: str
    tables: list[str]
    columns: list[str]
    source: Source
    status: str = "active"  # active or stale (set by the Background Step; never re-checked)
    times_loaded: int = 0  # usage marker: Sessions that started with this Fact loaded
    times_used: int = 0  # usage marker: loaded Sessions whose queries touched its tables/columns

    def render(self, show_stale: bool = True) -> str:
        parts = []
        if self.tables:
            parts.append("tables: " + ", ".join(self.tables))
        if self.columns:
            parts.append("columns: " + ", ".join(self.columns))
        s = self.source
        parts.append(f"source: session {s.session_id} turns {s.first_turn}-{s.last_turn}")
        parts.append(f"used {self.times_used}x")
        flag = " (stale)" if show_stale and self.status == "stale" else ""
        return f"- F{self.id}{flag}: {self.claim} [{'; '.join(parts)}]"

    def names(self) -> set[str]:
        return {n.lower() for n in self.tables} | {_column_name(c) for c in self.columns}


def _column_name(column: str) -> str:
    return column.rsplit(".", 1)[-1].lower()


def words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"\w+", text)}


def queries_of(turns: list[tuple[int, str, str]] | list[Turn]) -> list[tuple[str, str | None]]:
    """(sql, result) per QUERY in a Session; result is None when the query failed or got none."""
    rows = [(t.role, t.content) if isinstance(t, Turn) else (t[1], t[2]) for t in turns]
    out: list[tuple[str, str | None]] = []
    for i, (role, content) in enumerate(rows):
        if role == "assistant" and content.startswith("QUERY: "):
            result = rows[i + 1][1] if i + 1 < len(rows) and rows[i + 1][0] == "user" else None
            if result is not None and classify_result(result) == "error":
                result = None
            out.append((content[len("QUERY: ") :], result))
    return out


def check_fact(fact: Fact, log: RawLog, check_names: bool = True) -> str | None:
    """The code check: None if the Fact is acceptable, else the reason it is rejected.

    The source must resolve to real Raw Log turns. With `check_names`, every table and column
    the Fact names must also appear in the SQL of a successful query of its source Session (a
    name only in a result does not count). Verdicts that drop a Fact skip the name check."""
    turns = log.turns_of(fact.source.session_id)
    src = fact.source
    if not turns:
        return f"source session {src.session_id} does not exist"
    if not (1 <= src.first_turn <= src.last_turn <= len(turns)):
        return (
            f"source turns {src.first_turn}-{src.last_turn} do not exist "
            f"in session {src.session_id}"
        )
    if not check_names:
        return None
    seen: set[str] = set()
    for sql, result in queries_of(turns):
        if result is not None:
            seen |= words(sql)
    for table in fact.tables:
        if table.lower() not in seen:
            return (
                f"table {table!r} never appeared in a successful query of session {src.session_id}"
            )
    for column in fact.columns:
        if _column_name(column) not in seen:
            return (
                f"column {column!r} never appeared in a successful query of "
                f"session {src.session_id}"
            )
    return None


@dataclass
class FactSheet:
    """At most `max_facts` Facts and `max_tokens` rendered tokens; least-used evicted first."""

    max_facts: int = MAX_FACTS
    max_tokens: int = MAX_TOKENS
    facts: dict[int, Fact] = field(default_factory=dict)
    _next_id: int = 1
    show_stale: bool = True  # False for the Fact Sheet control: it never flags a Fact stale

    def render(self) -> str:
        return "\n".join(f.render(self.show_stale) for f in self.facts.values())

    def tokens(self) -> int:
        return estimate_tokens(self.render())

    def new_id(self) -> int:
        self._next_id += 1
        return self._next_id - 1

    def put(self, fact: Fact, protected: set[int]) -> list[Fact]:
        """Add or replace a Fact (keeping the usage markers of the one it replaces), then evict
        until under both caps. Facts in `protected` (written this step) go last."""
        old = self.facts.get(fact.id)
        if old:
            fact.times_loaded, fact.times_used = old.times_loaded, old.times_used
            del self.facts[fact.id]  # re-inserted last: it is now the newest
        self.facts[fact.id] = fact
        evicted: list[Fact] = []
        while len(self.facts) > self.max_facts or self.tokens() > self.max_tokens:
            # least used first; ties go to the oldest. Facts written this step go last.
            victim = min(
                self.facts.values(),
                key=lambda f: (f.id in protected, f.times_used, f.times_loaded, f.id),
            )
            evicted.append(victim)
            del self.facts[victim.id]
        return evicted


def session_queries(turns: list[Turn]) -> list[tuple[str, bool]]:
    """(sql, errored) per QUERY in a Session. A query with no result turn is not errored."""
    rows = [(t.role, t.content) for t in turns]
    out: list[tuple[str, bool]] = []
    for i, (role, content) in enumerate(rows):
        if role == "assistant" and content.startswith("QUERY: "):
            result = rows[i + 1][1] if i + 1 < len(rows) and rows[i + 1][0] == "user" else None
            errored = result is not None and classify_result(result) == "error"
            out.append((content[len("QUERY: ") :], errored))
    return out


class FactStore:
    """The Fact Sheet plus everything around it: checking proposals, usage markers, the text
    loaded at the start of a Session. Shared by the Fact Sheet and logmem Memory Setups."""

    def __init__(
        self, max_facts: int = MAX_FACTS, max_tokens: int = MAX_TOKENS, show_stale: bool = True
    ) -> None:
        self.max_facts, self.max_tokens, self.show_stale = max_facts, max_tokens, show_stale
        self.reset()

    def reset(self) -> None:
        self.sheet = FactSheet(self.max_facts, self.max_tokens, show_stale=self.show_stale)
        self.rejections: list[dict[str, Any]] = []
        self.evictions: list[dict[str, Any]] = []
        # One record per Session: the Facts it saw suspect, dropped, and served stale.
        self.stale_reports: list[dict[str, Any]] = []
        self._loaded: set[int] = set()
        self.served: set[int] = set()  # Facts shown to the agent this Session

    def start_session(self) -> str:
        """The Fact Sheet text for a new Session; notes which Facts that Session started with."""
        self._loaded = set(self.sheet.facts)
        self.served = set(self._loaded)
        for fact in self.sheet.facts.values():
            fact.times_loaded += 1
        if not self.sheet.facts:
            return "You have a Fact Sheet of what earlier questions taught you. It is empty."
        return (
            "Your Fact Sheet: Facts about the database, written after earlier questions "
            "(source = Session and turn numbers). They may be wrong now, because the database "
            "can change between questions: verify before relying on one.\n" + self.sheet.render()
        )

    def close_session(
        self,
        session_id: int,
        question_number: int | None,
        suspect: list[int] = (),  # type: ignore[assignment]
        dropped: list[int] = (),  # type: ignore[assignment]
        observed_stale: set[int] | frozenset[int] = frozenset(),
    ) -> dict[str, Any]:
        """Record this Session's stale-Fact report. `served_stale` is the Facts shown to the
        agent in this Session that the Session's Background Step then found stale: dropped, or
        marked stale (a Fact Sheet keeps those, still flagged)."""
        stale = {i for i, f in self.sheet.facts.items() if f.status == "stale"} | set(dropped)
        stale |= set(observed_stale)  # measurement only (Fact Sheet): never shown to the agent
        report = {
            "session": session_id,
            "question": question_number,
            "suspect": sorted(suspect),
            "dropped": sorted(dropped),
            "served_stale": sorted(self.served & stale),
        }
        self.stale_reports.append(report)
        return report

    def facts_naming(self, sql: str) -> list[int]:
        """Active Facts that name a table or column used in `sql`."""
        used = words(sql)
        return [
            f.id for f in self.sheet.facts.values() if f.status == "active" and f.names() & used
        ]

    def mark_used(self, turns: list[Turn]) -> None:
        touched: set[str] = set()
        for sql, _ in queries_of(turns):
            touched |= words(sql)
        for fact_id in self._loaded:
            fact = self.sheet.facts.get(fact_id)
            if fact and fact.names() & touched:
                fact.times_used += 1

    def apply(
        self,
        proposals: list[dict[str, Any]],
        session_id: int,
        log: RawLog,
        max_claim_chars: int,
    ) -> None:
        """Check each proposed Fact against the Raw Log and add the ones that pass."""
        protected: set[int] = set()
        for proposal in proposals:
            fact, problem = self._build(proposal, session_id, max_claim_chars)
            if fact is not None:
                # A stale verdict drops a Fact: it need not prove its names in a query.
                problem = check_fact(fact, log, check_names=fact.status != "stale")
            if fact is None or problem:
                self.rejections.append(
                    {"session": session_id, "proposal": proposal, "reason": problem}
                )
                continue
            protected.add(fact.id)
            for gone in self.sheet.put(fact, protected):
                self.evictions.append({"session": session_id, "fact": gone.id})

    def _build(
        self, proposal: dict[str, Any], session_id: int, max_claim: int
    ) -> tuple[Fact | None, str | None]:
        try:
            claim = str(proposal["claim"]).strip()
            tables = [str(t) for t in proposal.get("tables") or []]
            columns = [str(c) for c in proposal.get("columns") or []]
            source = Source(session_id, int(proposal["first_turn"]), int(proposal["last_turn"]))
            status = str(proposal.get("status") or "active")
            fact_id = proposal.get("id")
            # Ids start at 1; models often send 0 (or null) for "new Fact" despite the schema.
            fact_id = int(fact_id) if fact_id else None
        except (KeyError, TypeError, ValueError) as exc:
            return None, f"malformed Fact: {exc!r}"
        if not claim or len(claim) > max_claim:
            return None, f"claim is empty or longer than {max_claim} characters"
        if status not in ("active", "stale"):
            return None, f"unknown status {status!r}"
        if fact_id is not None and fact_id not in self.sheet.facts:
            return None, f"no Fact {fact_id} to update"
        if status == "stale" and fact_id is None:
            return None, "a stale verdict must name the Fact it drops (id)"
        if fact_id is None:
            fact_id = self.sheet.new_id()
        return Fact(fact_id, claim, tables, columns, source, status), None
