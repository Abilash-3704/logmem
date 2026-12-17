"""The logmem Memory Setup: the Fact Sheet plus an Index and `recall`.

The Background Step is the Fact Sheet setup's, unchanged, plus one extra output: the Session's
Index entry (added through `BackgroundConfig.extra_prompt` / `extra_outputs`). Storage, Facts
and Index all come from the standalone `logmem` package.
"""

from dataclasses import replace
from typing import Any

from logmem import Logmem
from logmem.core import FALLBACK_NOTICE
from logmem.facts import MAX_FACTS, MAX_TOKENS
from logmem_study.background import DEFAULT_BACKGROUND_CONFIG, BackgroundConfig, BackgroundStep
from logmem_study.provider import Provider, ToolSpec

INDEX_PROMPT = """\
Also fill index_entry with one Index entry for this Session. The Index holds pointers to \
Sessions, not content: summary is at most 3 short lines saying what the Session asked and found; \
tables and columns list the ones its queries used (names exactly as written in the SQL)."""

STALE_PROMPT = """\
Facts on the Fact Sheet flagged SUSPECT name a table or column that a query in this Session \
reported as missing. For each, list it in suspect_verdicts: "drop" only if this Session shows the \
Fact is no longer true (the object it names is gone or renamed, or its values contradict the \
claim); otherwise "confirm", including when you cannot tell. A Fact this Session shows to be no \
longer true is dropped too (set its status to "stale")."""

INDEX_OUTPUTS: dict[str, Any] = {
    "index_entry": {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "At most 3 lines."},
            "tables": {"type": "array", "items": {"type": "string"}},
            "columns": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["summary"],
    },
    "suspect_verdicts": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "verdict": {"type": "string", "enum": ["confirm", "drop"]},
            },
            "required": ["id", "verdict"],
        },
    },
}


def logmem_background_config(
    base: BackgroundConfig = DEFAULT_BACKGROUND_CONFIG,
) -> BackgroundConfig:
    """The shared Background Step configuration plus logmem's additions (the Index entry and the
    stale-Fact verdicts, including the per-Fact `status`), nothing else."""
    return replace(
        base,
        extra_prompt=f"{INDEX_PROMPT}\n\n{STALE_PROMPT}",
        extra_outputs=INDEX_OUTPUTS,
        extra_fact_properties={"status": {"type": "string", "enum": ["active", "stale"]}},
    )


_PROMPT = """\
You also have logmem, which holds what earlier questions (Sessions) taught you, stored in a Raw \
Log. Memory tools do not count against the query budget:
- recall(query): search the Fact Sheet and the Index (one entry per earlier Session: summary, \
tables, the SQL it ran, and a pointer to the Session). Any of your words may match, and word \
forms match ("reviewed" finds "reviews"); a table name finds the Sessions that used it. An empty \
query lists every Index entry. Index entries marked stale ran SQL that errored. If a query of \
yours fails or comes back empty, Facts about those tables become suspect and recall hides \
them: fall back to search and query on the Raw Log.
- search(query): full-text search over every turn of the Raw Log.
- query(sql): read-only SQL over the Raw Log tables; use describe to see them.
- describe(): the Raw Log's table layout and Fact Sheet statistics.
Try recall first. The database may have changed since a Session was recorded."""


def _tool(name: str, description: str, **properties: str) -> ToolSpec:
    return ToolSpec(
        name,
        description,
        {
            "type": "object",
            "properties": {k: {"type": v} for k, v in properties.items()},
            "required": list(properties) if name != "recall" else [],
        },
    )


class LogmemMemory:
    name = "logmem"

    def __init__(
        self,
        step: BackgroundStep,
        max_facts: int = MAX_FACTS,
        max_tokens: int = MAX_TOKENS,
    ) -> None:
        self.step = step
        self.core = Logmem(max_facts=max_facts, max_tokens=max_tokens)

    @property
    def background_provider(self) -> Provider:
        return self.step.provider

    def reset(self) -> None:
        self.core.reset()
        self.step.provider.calls.clear()

    def prompt_section(self) -> str:
        return f"{self.core.start_session()}\n\n{_PROMPT}"

    def tools(self) -> list[ToolSpec]:
        return [
            _tool(
                "recall",
                "Search the Fact Sheet and Index; empty query lists the Index.",
                query="string",
            ),
            _tool("search", "Full-text search over the Raw Log.", query="string"),
            _tool("query", "Read-only SQL over the Raw Log tables.", sql="string"),
            _tool("describe", "The Raw Log's table layout and Fact Sheet statistics."),
        ]

    def call(self, tool: str, arguments: dict[str, Any]) -> str:
        match tool:
            case "recall":
                return self.core.recall(str(arguments.get("query") or "")).render()
            case "search":
                return self.core.search(str(arguments.get("query", "")))
            case "query":
                return self.core.query(str(arguments.get("sql", "")))
            case "describe":
                return self.core.describe()
        raise KeyError(tool)

    @property
    def sheet(self):
        return self.core.facts.sheet

    @property
    def rejections(self) -> list[dict[str, Any]]:
        return self.core.facts.rejections

    @property
    def evictions(self) -> list[dict[str, Any]]:
        return self.core.facts.evictions

    @property
    def drops(self) -> list[dict[str, Any]]:
        return self.core.drops

    @property
    def stale_reports(self) -> list[dict[str, Any]]:
        return self.core.facts.stale_reports

    def observe_query(self, sql: str, observation: str) -> str:
        """The environment's reply to a QUERY. Returns the notice to append to the agent's tool
        result when this reply made Facts suspect ("" otherwise): fall back to the Raw Log."""
        return FALLBACK_NOTICE if self.core.observe_query(sql, observation) else ""

    def record_session(self, question_number, turns, started_at, ended_at) -> None:
        session_id = self.core.add_session(question_number, turns, started_at, ended_at)
        output = self.step.run(session_id, question_number, turns, self.core.render_sheet())
        config = self.step.config
        self.core.apply_facts(
            session_id,
            output.facts[: config.max_facts_per_step],
            config.max_claim_chars,
            _verdicts(output.arguments.get("suspect_verdicts")),
            question_number,
        )
        self.core.add_index_entry(
            session_id, question_number, turns, output.arguments.get("index_entry")
        )


def _verdicts(raw: Any) -> dict[int, str]:
    out: dict[int, str] = {}
    for item in raw if isinstance(raw, list) else []:
        try:
            out[int(item["id"])] = str(item["verdict"])
        except (KeyError, TypeError, ValueError):
            continue
    return out
