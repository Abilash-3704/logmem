"""The Background Step: the work done after a Session ends, while nobody is waiting.

Built once and shared by the Fact Sheet and logmem Memory Setups (ADR 0003: always Luna,
whatever the agent's model). `BackgroundConfig` is the one shared configuration object (model,
prompt, limits). Ticket-level extensions (logmem's Index entries) add to it with
`dataclasses.replace(config, extra_prompt=..., extra_outputs=...)` rather than copying the step:
extra output properties appear in the tool schema and come back untouched in
`BackgroundOutput.arguments`.

The step only asks the model for proposals. Checking them is the Memory Setup's job.

This is deliberately not `logmem.background` (the standalone tool's step): that one has a
coding-agent prompt and no provider adapter. This one has the benchmark's SQLite prompt and runs
through the study's `Provider` (Session/Background cost tags, spending guard, clock, fake model).
Both share `render_session`, `load_env` and `require_api_key` from `logmem.background`, and the
same Fact/Index core; the model-call layers cannot merge without the tool depending on the study.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from logmem.background import render_session as render_turns
from logmem_study.clock import Clock
from logmem_study.ledger import SpendingGuard
from logmem_study.models import DEFAULT_MODELS_PATH, load_model
from logmem_study.provider import Message, Phase, Provider, Request, ToolSpec
from logmem_study.rawlog import Turn

BACKGROUND_MODEL = "luna"  # ADR 0003

FACT_INSTRUCTIONS = """\
You maintain a Fact Sheet: short, verified claims about an unknown SQLite database that an agent \
is exploring to answer questions. You are shown one finished Session (numbered turns) and the \
current Fact Sheet. Call submit_facts once with Facts worth keeping for future Sessions: \
table and column names, their meaning, join keys, value formats. Rules:
- Only claim what the Session actually showed: tables and columns must appear in a query that \
succeeded. Never guess.
- Each Fact cites its source as first_turn and last_turn (turn numbers in this Session).
- Name every table and column the claim is about in `tables` and `columns`.
- To correct or refresh an existing Fact, repeat its id; otherwise omit id.
- Do not repeat Facts that are already on the Fact Sheet and still true. Submit an empty \
list if there is nothing new."""


@dataclass(frozen=True)
class BackgroundConfig:
    model: str = BACKGROUND_MODEL
    prompt: str = FACT_INSTRUCTIONS
    max_facts_per_step: int = 10  # proposals beyond this are ignored
    max_claim_chars: int = 300
    max_turn_chars: int = 1500  # each turn is cut to this when shown to the model
    max_session_chars: int = 30000  # the shown Session is cut to this
    extra_prompt: str = ""
    extra_outputs: dict[str, Any] = field(default_factory=dict)  # extra tool-schema properties
    extra_fact_properties: dict[str, Any] = field(default_factory=dict)  # extra per-Fact fields

    @property
    def instructions(self) -> str:
        return f"{self.prompt}\n\n{self.extra_prompt}" if self.extra_prompt else self.prompt

    def tool(self) -> ToolSpec:
        fact = {
            "type": "object",
            "properties": {
                "id": {
                    "type": "integer",
                    "description": "Id of an existing Fact to replace.",
                },
                "claim": {"type": "string"},
                "tables": {"type": "array", "items": {"type": "string"}},
                "columns": {"type": "array", "items": {"type": "string"}},
                "first_turn": {"type": "integer"},
                "last_turn": {"type": "integer"},
                **self.extra_fact_properties,
            },
            "required": ["claim", "first_turn", "last_turn"],
        }
        properties = {"facts": {"type": "array", "items": fact}, **self.extra_outputs}
        return ToolSpec(
            "submit_facts",
            "Submit the Facts to add or update.",
            {"type": "object", "properties": properties, "required": ["facts"]},
        )


DEFAULT_BACKGROUND_CONFIG = BackgroundConfig()


@dataclass
class BackgroundOutput:
    facts: list[dict[str, Any]]  # raw, unchecked proposals
    arguments: dict[str, Any]  # the whole tool call, for extensions
    called: bool  # False if the model did not call submit_facts


def render_session(turns: list[Turn], config: BackgroundConfig) -> str:
    """The Session as numbered turns; numbers match the Raw Log's `seq`."""
    return render_turns(turns, config.max_turn_chars, config.max_session_chars)


class BackgroundStep:
    """Runs the finished Session plus the current Fact Sheet through the background model."""

    def __init__(self, provider: Provider, config: BackgroundConfig = DEFAULT_BACKGROUND_CONFIG):
        self.provider = provider
        self.config = config

    def run(
        self, session_id: int, question_number: int | None, turns: list[Turn], fact_sheet: str
    ) -> BackgroundOutput:
        content = (
            f"Fact Sheet now:\n{fact_sheet or '(empty)'}\n\n"
            f"Finished Session {session_id} (Question {question_number}):\n"
            f"{render_session(turns, self.config)}"
        )
        reply = self.provider.generate(
            Request(
                self.config.instructions,
                [Message("user", content)],
                [self.config.tool()],
                Phase.BACKGROUND,
            ),
            question=question_number,
        )
        for call in reply.tool_calls:
            if call.name == "submit_facts":
                raw = call.arguments.get("facts")
                facts = [f for f in raw if isinstance(f, dict)] if isinstance(raw, list) else []
                return BackgroundOutput(facts, dict(call.arguments), True)
        return BackgroundOutput([], {}, False)


def build_background_provider(
    agent_provider: Provider,
    config: BackgroundConfig = DEFAULT_BACKGROUND_CONFIG,
    models_path: Path = DEFAULT_MODELS_PATH,
) -> Provider:
    """A provider for the Background Step: its own model (Luna), but the agent provider's
    backend, clock and spending guard, so the one ledger covers both."""
    guard: SpendingGuard = agent_provider.guard
    clock: Clock = agent_provider.clock
    return Provider(agent_provider.backend, load_model(config.model, models_path), clock, guard)
