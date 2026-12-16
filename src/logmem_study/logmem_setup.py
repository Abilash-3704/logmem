"""The logmem Memory Setup: the Fact Sheet plus an Index and `recall`.

The Background Step is the Fact Sheet setup's, unchanged, plus one extra output: the Session's
Index entry (added through `BackgroundConfig.extra_prompt` / `extra_outputs`). Storage, Facts
and Index all come from the standalone `logmem` package.
"""

from dataclasses import replace
from typing import Any

from logmem import Logmem
from logmem.facts import MAX_FACTS, MAX_TOKENS
from logmem_study.background import DEFAULT_BACKGROUND_CONFIG, BackgroundConfig, BackgroundStep
from logmem_study.provider import Provider, ToolSpec

INDEX_PROMPT = """\
Also fill index_entry with one Index entry for this Session. The Index holds pointers to \
Sessions, not content: summary is at most 3 short lines saying what the Session asked and found; \
tables and columns list the ones its queries used (names exactly as written in the SQL)."""

INDEX_OUTPUTS: dict[str, Any] = {
    "index_entry": {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "At most 3 lines."},
            "tables": {"type": "array", "items": {"type": "string"}},
            "columns": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["summary"],
    }
}


def logmem_background_config(
    base: BackgroundConfig = DEFAULT_BACKGROUND_CONFIG,
) -> BackgroundConfig:
    """The shared Background Step configuration plus the Index additions, nothing else."""
    return replace(base, extra_prompt=INDEX_PROMPT, extra_outputs=INDEX_OUTPUTS)


_PROMPT = """\
You also have logmem, which holds what earlier questions (Sessions) taught you, stored in a Raw \
Log. Memory tools do not count against the query budget:
- recall(query): search the Fact Sheet and the Index (one entry per earlier Session: summary, \
tables, the SQL it ran, and a pointer to the Session). Any of your words may match, and word \
forms match ("reviewed" finds "reviews"); a table name finds the Sessions that used it. An empty \
query lists every Index entry. Index entries marked stale ran SQL that errored.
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

    def record_session(self, question_number, turns, started_at, ended_at) -> None:
        session_id = self.core.add_session(question_number, turns, started_at, ended_at)
        output = self.step.run(session_id, question_number, turns, self.core.facts.sheet.render())
        config = self.step.config
        self.core.apply_facts(
            session_id, output.facts[: config.max_facts_per_step], config.max_claim_chars
        )
        self.core.add_index_entry(
            session_id, question_number, turns, output.arguments.get("index_entry")
        )
