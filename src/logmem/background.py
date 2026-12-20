"""A thin Background Step for the standalone tool.

After a Session ends, one model call reads the Session and the current Fact Sheet and proposes
Facts and the Session's Index entry; the core checks the Facts against the Raw Log. The model
sits behind a one-method interface (`LLM`) so tests use a scripted stub. The default is
OpenAI Luna, with the key from OPENAI_API_KEY (environment or a `.env` file).

Why the benchmark study has a second Background Step (ADR 0003): this one is the
standalone tool's, for coding-agent Sessions (project facts, a plain `LLM` interface, no cost
ledger). The study's is the benchmark's: SQLite-database prompt, the study's provider adapter (cost
tagged Session/Background, spending guard, injectable clock, scripted fake model), and one
`BackgroundConfig` shared by the Fact Sheet and logmem setups. Unifying them would put either
benchmark prompts in the tool or the provider/ledger in a package that must not depend on the
study, so they share only the helpers that are genuinely identical (`render_session`, `load_env`,
`require_api_key`) and the same `logmem` Fact/Index core.
"""

import json
import os
from pathlib import Path
from typing import Any, Protocol

from logmem.core import Logmem
from logmem.rawlog import Turn

DEFAULT_MODEL = "gpt-6-luna"  # Luna; override with LOGMEM_MODEL
MAX_FACTS_PER_STEP = 10
MAX_TURN_CHARS = 1500
MAX_SESSION_CHARS = 30000

INSTRUCTIONS = """\
You maintain a Fact Sheet for a developer's coding agent: short, verified claims about the \
project the agent works in (where things live, commands that work, conventions, decisions, \
gotchas). You are shown one finished Session (numbered turns) and the current Fact Sheet. Call \
submit_memory once. Rules:
- facts: only claims this Session actually showed. Never guess. Each cites first_turn and \
last_turn (turn numbers in this Session). Put any database tables or columns it is about in \
`tables` and `columns`, else leave them empty.
- To correct or refresh an existing Fact repeat its id; for a new Fact omit id (never invent \
an id); set status "stale" for a Fact this \
Session showed to be no longer true. Do not repeat Facts that are still true. Submit an empty \
list if there is nothing new.
- index_entry: one entry for this Session. The Index holds pointers to Sessions, not content: \
summary is at most 3 short lines on what was asked and done; tables and columns list database \
names its SQL used (empty if none).
- suspect_verdicts: for Facts flagged SUSPECT (a query reported a table or column they name as \
missing), "drop" only if this Session shows the Fact is no longer true; otherwise "confirm", \
including when you cannot tell."""

TOOL: dict[str, Any] = {
    "name": "submit_memory",
    "description": "Submit the Facts to add or update and the Session's Index entry.",
    "parameters": {
        "type": "object",
        "properties": {
            "facts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {
                            "type": "integer",
                            "description": "Id of an existing Fact to replace; omit for a new one.",
                        },
                        "claim": {"type": "string"},
                        "tables": {"type": "array", "items": {"type": "string"}},
                        "columns": {"type": "array", "items": {"type": "string"}},
                        "first_turn": {"type": "integer"},
                        "last_turn": {"type": "integer"},
                        "status": {"type": "string", "enum": ["active", "stale"]},
                    },
                    "required": ["claim", "first_turn", "last_turn"],
                },
            },
            "index_entry": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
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
        },
        "required": ["facts", "index_entry"],
    },
}


class LLM(Protocol):
    def complete(self, system: str, user: str, tool: dict[str, Any]) -> dict[str, Any] | None:
        """Call the model, forcing the one `tool`; return its arguments (None if it declined)."""
        ...


class OpenAILLM:
    """Luna through the OpenAI Responses API. Never constructed in tests."""

    def __init__(self, model: str | None = None) -> None:
        load_env()
        require_api_key()
        from openai import OpenAI

        self._client = OpenAI()
        self.model = model or os.environ.get("LOGMEM_MODEL") or DEFAULT_MODEL

    def complete(self, system: str, user: str, tool: dict[str, Any]) -> dict[str, Any] | None:
        response = self._client.responses.create(
            model=self.model,
            instructions=system,
            input=[{"role": "user", "content": user}],
            tools=[{"type": "function", **tool}],
            reasoning={"effort": "low"},
            store=False,
        )
        for item in response.output:
            if getattr(item, "type", "") == "function_call" and item.name == tool["name"]:
                try:
                    args = json.loads(item.arguments)
                except json.JSONDecodeError:
                    return None
                return args if isinstance(args, dict) else None
        return None


def load_env(*dirs: Path) -> None:
    """Read OPENAI_API_KEY from `.env` files (real environment variables win)."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for d in (*dirs, Path.cwd()):  # explicit paths only: never search up from this file
        load_dotenv(d / ".env")


def require_api_key() -> None:
    if not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not set (environment or .env)")


def render_session(
    turns: list[Turn],
    max_turn_chars: int = MAX_TURN_CHARS,
    max_session_chars: int = MAX_SESSION_CHARS,
) -> str:
    """The Session as numbered turns (numbers match the Raw Log's `seq`), long turns cut."""
    lines: list[str] = []
    total = 0
    for seq, turn in enumerate(turns, start=1):
        content = turn.content
        if len(content) > max_turn_chars:
            content = content[:max_turn_chars] + " ...(cut)"
        line = f"[{seq}] {turn.role}: {content}"
        total += len(line) + 1
        if total > max_session_chars:
            lines.append(f"(Session cut here: turns {seq}-{len(turns)} not shown)")
            break
        lines.append(line)
    return "\n".join(lines)


def run_background_step(
    mem: Logmem, llm: LLM, session_id: int, turns: list[Turn], question_number: int | None = None
) -> dict[str, Any]:
    """Ask the model for Facts and the Index entry, apply them. Returns the Session's stale-Fact
    report plus `index_entry` (the proposal kept, for rebuilding the Index later)."""
    user = (
        f"Fact Sheet now:\n{mem.render_sheet() or '(empty)'}\n\n"
        f"Finished Session {session_id}:\n{render_session(turns)}"
    )
    args = llm.complete(INSTRUCTIONS, user, TOOL) or {}
    raw = args.get("facts")
    facts = (
        [f for f in raw if isinstance(f, dict)][:MAX_FACTS_PER_STEP]
        if isinstance(raw, list)
        else []
    )
    verdicts = {
        int(v["id"]): str(v["verdict"])
        for v in args.get("suspect_verdicts") or []
        if isinstance(v, dict) and str(v.get("id", "")).lstrip("-").isdigit()
    }
    report = mem.apply_facts(session_id, facts, verdicts=verdicts, question_number=question_number)
    proposal = args.get("index_entry") if isinstance(args.get("index_entry"), dict) else None
    mem.add_index_entry(session_id, question_number, turns, proposal)
    return {**report, "index_entry": proposal, "called": bool(args)}
