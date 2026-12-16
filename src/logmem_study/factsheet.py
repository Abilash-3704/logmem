"""The Fact Sheet Memory Setup: Facts written by the Background Step, loaded next Session.

No Index and no stale-Fact checks (a Fact marked stale stays, flagged): the simple baseline.
The Raw Log is shared with the other Memory Setups (Facts point into it) but is not offered
to the agent as tools here. The Fact machinery itself lives in the standalone `logmem` package.
"""

from typing import Any

from logmem.facts import (  # noqa: F401  (re-exported: the study's long-standing import path)
    MAX_FACTS,
    MAX_TOKENS,
    Fact,
    FactSheet,
    FactStore,
    Source,
    check_fact,
    estimate_tokens,
    queries_of,
)
from logmem_study.background import BackgroundStep
from logmem_study.memory import RawLogMemory
from logmem_study.provider import Provider, ToolSpec


class FactSheetMemory:
    name = "fact-sheet"

    def __init__(
        self,
        step: BackgroundStep,
        max_facts: int = MAX_FACTS,
        max_tokens: int = MAX_TOKENS,
    ) -> None:
        self.step = step
        self.raw = RawLogMemory()  # the shared Raw Log
        self.facts = FactStore(max_facts, max_tokens)

    @property
    def sheet(self) -> FactSheet:
        return self.facts.sheet

    @property
    def rejections(self) -> list[dict[str, Any]]:
        return self.facts.rejections

    @property
    def evictions(self) -> list[dict[str, Any]]:
        return self.facts.evictions

    @property
    def stale_reports(self) -> list[dict[str, Any]]:
        return self.facts.stale_reports

    @property
    def background_provider(self) -> Provider:
        return self.step.provider

    def reset(self) -> None:
        self.raw.reset()
        self.facts.reset()
        self.step.provider.calls.clear()

    def prompt_section(self) -> str:
        """Called once as each Session starts; notes which Facts that Session started with."""
        return self.facts.start_session()

    def tools(self) -> list[ToolSpec]:
        return []

    def call(self, tool: str, arguments: dict[str, Any]) -> str:
        raise KeyError(tool)

    def record_session(self, question_number, turns, started_at, ended_at) -> None:
        session_id = self.raw.log.add_session(question_number, turns, started_at, ended_at)
        self.facts.mark_used(turns)
        output = self.step.run(session_id, question_number, turns, self.sheet.render())
        config = self.step.config
        self.facts.apply(
            output.facts[: config.max_facts_per_step],
            session_id,
            self.raw.log,
            config.max_claim_chars,
        )
        self.facts.close_session(session_id, question_number)  # report only: no checks
