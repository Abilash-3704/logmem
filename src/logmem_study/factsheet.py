"""The Fact Sheet Memory Setup: Facts written by the Background Step, loaded next Session.

No Index and no stale-fact checks: the simple background-memory baseline. The Raw Log is
shared with the other Memory Setups (Facts point into it) but is not offered to the agent as
tools here.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from logmem_study.background import BackgroundStep
from logmem_study.memory import RawLogMemory
from logmem_study.provider import Provider, ToolSpec
from logmem_study.rawlog import RawLog, Turn

MAX_FACTS = 40
MAX_TOKENS = 1500
_FAILURE_MARKERS = ("sql error", "error:", "no such")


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

    def render(self) -> str:
        parts = []
        if self.tables:
            parts.append("tables: " + ", ".join(self.tables))
        if self.columns:
            parts.append("columns: " + ", ".join(self.columns))
        s = self.source
        parts.append(f"source: session {s.session_id} turns {s.first_turn}-{s.last_turn}")
        parts.append(f"used {self.times_used}x")
        flag = " (stale)" if self.status == "stale" else ""
        return f"- F{self.id}{flag}: {self.claim} [{'; '.join(parts)}]"

    def names(self) -> set[str]:
        return {n.lower() for n in self.tables} | {_column_name(c) for c in self.columns}


def _column_name(column: str) -> str:
    return column.rsplit(".", 1)[-1].lower()


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"\w+", text)}


def queries_of(turns: list[tuple[int, str, str]] | list[Turn]) -> list[tuple[str, str | None]]:
    """(sql, result) per QUERY in a Session; result is None when the query failed or got none."""
    rows = [(t.role, t.content) if isinstance(t, Turn) else (t[1], t[2]) for t in turns]
    out: list[tuple[str, str | None]] = []
    for i, (role, content) in enumerate(rows):
        if role == "assistant" and content.startswith("QUERY: "):
            result = rows[i + 1][1] if i + 1 < len(rows) and rows[i + 1][0] == "user" else None
            if result is not None and any(m in result.lower() for m in _FAILURE_MARKERS):
                result = None
            out.append((content[len("QUERY: ") :], result))
    return out


def check_fact(fact: Fact, log: RawLog) -> str | None:
    """The code check: None if the Fact is acceptable, else the reason it is rejected."""
    turns = log.turns_of(fact.source.session_id)
    src = fact.source
    if not turns:
        return f"source session {src.session_id} does not exist"
    if not (1 <= src.first_turn <= src.last_turn <= len(turns)):
        return (
            f"source turns {src.first_turn}-{src.last_turn} do not exist "
            f"in session {src.session_id}"
        )
    seen: set[str] = set()
    for sql, result in queries_of(turns):
        if result is not None:
            seen |= _words(sql) | _words(result)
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

    def render(self) -> str:
        return "\n".join(f.render() for f in self.facts.values())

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


class FactSheetMemory:
    name = "fact-sheet"

    def __init__(
        self,
        step: BackgroundStep,
        max_facts: int = MAX_FACTS,
        max_tokens: int = MAX_TOKENS,
    ) -> None:
        self.step = step
        self.max_facts, self.max_tokens = max_facts, max_tokens
        self.raw = RawLogMemory()  # the shared Raw Log
        self.sheet = FactSheet(max_facts, max_tokens)
        self.rejections: list[dict[str, Any]] = []
        self.evictions: list[dict[str, Any]] = []
        self._loaded: set[int] = set()

    @property
    def background_provider(self) -> Provider:
        return self.step.provider

    def reset(self) -> None:
        self.raw.reset()
        self.sheet = FactSheet(self.max_facts, self.max_tokens)
        self.rejections, self.evictions = [], []
        self._loaded = set()
        self.step.provider.calls.clear()

    # ---- what the agent sees ----------------------------------------------------------

    def prompt_section(self) -> str:
        """Called once as each Session starts; notes which Facts that Session started with."""
        self._loaded = set(self.sheet.facts)
        for fact in self.sheet.facts.values():
            fact.times_loaded += 1
        if not self.sheet.facts:
            return "You have a Fact Sheet of what earlier questions taught you. It is empty."
        return (
            "Your Fact Sheet: Facts about the database, written after earlier questions "
            "(source = Session and turn numbers). They may be wrong now, because the database "
            "can change between questions: verify before relying on one.\n" + self.sheet.render()
        )

    def tools(self) -> list[ToolSpec]:
        return []

    def call(self, tool: str, arguments: dict[str, Any]) -> str:
        raise KeyError(tool)

    # ---- the Background Step ---------------------------------------------------------

    def record_session(self, question_number, turns, started_at, ended_at) -> None:
        session_id = self.raw.log.add_session(question_number, turns, started_at, ended_at)
        self._mark_used(turns)
        output = self.step.run(session_id, question_number, turns, self.sheet.render())
        config = self.step.config
        protected: set[int] = set()
        for proposal in output.facts[: config.max_facts_per_step]:
            fact, problem = self._build(proposal, session_id, config.max_claim_chars)
            if fact is not None:
                problem = check_fact(fact, self.raw.log)
            if fact is None or problem:
                self.rejections.append(
                    {"session": session_id, "proposal": proposal, "reason": problem}
                )
                continue
            protected.add(fact.id)
            for gone in self.sheet.put(fact, protected):
                self.evictions.append({"session": session_id, "fact": gone.id})

    def _mark_used(self, turns: list[Turn]) -> None:
        touched: set[str] = set()
        for sql, _ in queries_of(turns):
            touched |= _words(sql)
        for fact_id in self._loaded:
            fact = self.sheet.facts.get(fact_id)
            if fact and fact.names() & touched:
                fact.times_used += 1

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
            fact_id = int(fact_id) if fact_id is not None else None
        except (KeyError, TypeError, ValueError) as exc:
            return None, f"malformed Fact: {exc!r}"
        if not claim or len(claim) > max_claim:
            return None, f"claim is empty or longer than {max_claim} characters"
        if status not in ("active", "stale"):
            return None, f"unknown status {status!r}"
        if fact_id is not None and fact_id not in self.sheet.facts:
            return None, f"no Fact {fact_id} to update"
        if fact_id is None:
            fact_id = self.sheet.new_id()
        return Fact(fact_id, claim, tables, columns, source, status), None
