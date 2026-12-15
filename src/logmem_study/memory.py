"""Memory Setups as seen by the shared tool loop: the tools they add and what they store."""

import shutil
import tempfile
from pathlib import Path
from typing import Any, Protocol

from logmem_study.provider import ToolSpec
from logmem_study.rawlog import RawLog, Turn

BASE_PROMPT = """\
You are an agent answering questions about an unknown SQLite database. You cannot see its \
schema: discover it by running SQL.

Act by calling exactly one of these tools per step:
- run_sql(sql): run an exploratory SQL statement against the live database and see the result.
- answer(value): submit your final answer as the exact value (a number or short text), \
not a description of how to get it.

Each exploratory query counts against a small per-question budget and lowers your reward, so \
use as few as you can. The database can change between questions, so check before relying on \
anything you assumed earlier."""

ACTION_TOOLS = [
    ToolSpec(
        "run_sql",
        "Run one SQL statement against the live database and return its result.",
        {
            "type": "object",
            "properties": {"sql": {"type": "string"}},
            "required": ["sql"],
        },
    ),
    ToolSpec(
        "answer",
        "Submit the final answer to the current question.",
        {
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
        },
    ),
]


class MemorySetup(Protocol):
    name: str

    def prompt_section(self) -> str: ...
    def tools(self) -> list[ToolSpec]: ...
    def call(self, tool: str, arguments: dict[str, Any]) -> str: ...
    def record_session(
        self, question_number: int | None, turns: list[Turn], started_at: str, ended_at: str
    ) -> None: ...
    def reset(self) -> None: ...


def system_prompt(memory: MemorySetup) -> str:
    """One base prompt for every Memory Setup; only the memory section differs."""
    section = memory.prompt_section()
    return f"{BASE_PROMPT}\n\n{section}" if section else BASE_PROMPT


class NoMemory:
    name = "no-memory"

    def prompt_section(self) -> str:
        return ""

    def tools(self) -> list[ToolSpec]:
        return []

    def call(self, tool: str, arguments: dict[str, Any]) -> str:
        raise KeyError(tool)

    def record_session(self, question_number, turns, started_at, ended_at) -> None:
        pass

    def reset(self) -> None:
        pass


_RAW_LOG_PROMPT = """\
You have a Raw Log: every earlier question you worked on (a Session) is stored word for word, \
including your queries, their results and errors, and the feedback you received. Use it \
instead of re-exploring when it can help. Memory tools do not count against the query budget:
- memory_list(limit): recent Sessions.
- memory_search(query): full-text search over all turns.
- memory_read(session_id): every turn of one Session.
- memory_query(sql): read-only SQL over the tables sessions(id, question_number, started_at, \
ended_at, turn_count) and turns(id, session_id, seq, role, content, timestamp).
The database may have changed since a Session was recorded."""


def _tool(name: str, description: str, **properties: str) -> ToolSpec:
    return ToolSpec(
        name,
        description,
        {
            "type": "object",
            "properties": {k: {"type": v} for k, v in properties.items()},
            "required": [k for k in properties if k != "limit"],
        },
    )


class RawLogMemory:
    name = "raw-log"

    def __init__(self) -> None:
        self._dir: Path | None = None
        self._log: RawLog | None = None
        self.reset()

    @property
    def log(self) -> RawLog:
        assert self._log is not None
        return self._log

    def reset(self) -> None:
        """Start from an empty Raw Log in a fresh file: a new Run never sees an old one."""
        if self._log is not None:
            self._log.close()
        if self._dir is not None:
            shutil.rmtree(self._dir, ignore_errors=True)
        self._dir = Path(tempfile.mkdtemp(prefix="logmem-rawlog-"))
        self._log = RawLog(self._dir / "raw.db")

    def prompt_section(self) -> str:
        return _RAW_LOG_PROMPT

    def tools(self) -> list[ToolSpec]:
        return [
            _tool("memory_list", "List recent Sessions in the Raw Log.", limit="integer"),
            _tool("memory_search", "Full-text search over the Raw Log.", query="string"),
            _tool("memory_read", "Read every turn of one Session.", session_id="integer"),
            _tool("memory_query", "Read-only SQL over the Raw Log tables.", sql="string"),
        ]

    def call(self, tool: str, arguments: dict[str, Any]) -> str:
        try:
            match tool:
                case "memory_list":
                    return self.log.list_sessions(int(arguments.get("limit") or 20))
                case "memory_search":
                    return self.log.search(str(arguments.get("query", "")))
                case "memory_read":
                    return self.log.read(int(arguments["session_id"]))
                case "memory_query":
                    return self.log.query(str(arguments.get("sql", "")))
        except (KeyError, TypeError, ValueError) as exc:
            return f"Bad arguments for {tool}: {exc!r}"
        raise KeyError(tool)

    def record_session(self, question_number, turns, started_at, ended_at) -> None:
        self.log.add_session(question_number, turns, started_at, ended_at)
