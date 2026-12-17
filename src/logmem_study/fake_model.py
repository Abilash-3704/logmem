"""The scripted fake model: the only fake in the system, sitting behind the provider adapter.

It is scripted by situation ("a memory tool is available and unused", "the last query
errored"), never by exact prompt text, so prompt wording can change without breaking tests.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass

from logmem_study.clock import ManualClock
from logmem_study.models import ModelConfig
from logmem_study.provider import BackendReply, Message, Phase, Request, ToolCall, Usage

_FAILURE_MARKERS = ("sql error", "error:", "no such")


@dataclass(frozen=True)
class Situation:
    """What the fake can see of the conversation, reduced to facts about the situation."""

    phase: Phase
    tool_names: frozenset[str]
    memory_tools_available: bool
    memory_calls_so_far: int
    queries_so_far: int
    last_result: str | None
    last_result_failed: bool
    last_result_empty: bool
    retries_so_far: int  # run_sql calls made straight after a failed result


@dataclass(frozen=True)
class Call:
    tool: str
    arguments: dict


@dataclass(frozen=True)
class Say:
    text: str


@dataclass(frozen=True)
class Rule:
    when: Callable[[Situation], bool]
    then: Callable[[Situation], Call | Say]


ACTION_TOOLS = {"run_sql", "answer"}


def situation_of(request: Request) -> Situation:
    names = frozenset(t.name for t in request.tools)
    memory = names - ACTION_TOOLS
    calls = [(m, c) for m in request.messages for c in m.tool_calls]
    results = [m for m in request.messages if m.role == "tool" or m.role == "user"]
    last = results[-1].content if results else None
    failed = last is not None and any(k in last.lower() for k in _FAILURE_MARKERS)
    retries = 0
    previous_failed = False
    by_id = {m.tool_call_id: m.content for m in request.messages if m.role == "tool"}
    for _, call in calls:
        if call.name == "run_sql" and previous_failed:
            retries += 1
        out = (by_id.get(call.id) or "").lower()
        previous_failed = any(k in out for k in _FAILURE_MARKERS)
    return Situation(
        phase=request.phase,
        tool_names=names,
        memory_tools_available=bool(memory),
        memory_calls_so_far=sum(1 for _, c in calls if c.name in memory),
        queries_so_far=sum(1 for _, c in calls if c.name == "run_sql"),
        last_result=last,
        last_result_failed=failed,
        last_result_empty=last is not None and ("(no rows)" in last or "No matches" in last),
        retries_so_far=retries,
    )


def default_script(answer: str = "42") -> list[Rule]:
    """Memory tool first if there is one; explore once; retry once after an error; answer."""

    def first_tool(s: Situation) -> str:
        if "memory_list" in s.tool_names:
            return "memory_list"
        return sorted(s.tool_names - ACTION_TOOLS)[0]

    return [
        Rule(
            lambda s: s.memory_tools_available and s.memory_calls_so_far == 0,
            lambda s: Call(first_tool(s), {}),
        ),
        Rule(
            lambda s: s.last_result_failed and s.retries_so_far < 1,
            lambda s: Call(
                "run_sql", {"sql": "SELECT name FROM sqlite_master WHERE name = 'products'"}
            ),
        ),
        Rule(
            lambda s: s.queries_so_far == 0,
            lambda s: Call(
                "run_sql", {"sql": "SELECT name FROM sqlite_master WHERE name = 'products'"}
            ),
        ),
        Rule(lambda s: True, lambda s: Call("answer", {"value": answer})),
    ]


def default_background_script() -> list[Rule]:
    """The Background Step finds nothing worth keeping."""
    return [Rule(lambda s: True, lambda s: Call("submit_facts", {"facts": []}))]


class ScriptedBackend:
    """Backend that answers from the first matching rule and advances the clock per call."""

    def __init__(
        self,
        clock: ManualClock,
        rules: list[Rule] | None = None,
        call_seconds: float = 1.0,
        background_rules: list[Rule] | None = None,
    ) -> None:
        self.clock = clock
        self.rules = rules if rules is not None else default_script()
        self.background_rules = (
            background_rules if background_rules is not None else default_background_script()
        )
        self.call_seconds = call_seconds
        self.requests: list[Request] = []
        self._counter = 0

    def generate(self, request: Request, model: ModelConfig) -> BackendReply:
        self.requests.append(request)
        self.clock.advance(self.call_seconds)
        situation = situation_of(request)
        rules = self.rules
        if request.phase is Phase.BACKGROUND and self.background_rules is not None:
            rules = self.background_rules
        for rule in rules:
            if rule.when(situation):
                chosen = rule.then(situation)
                break
        else:
            raise AssertionError(f"no scripted rule matches {situation}")
        self._counter += 1
        calls: list[ToolCall] = []
        text = ""
        if isinstance(chosen, Call):
            calls = [ToolCall(f"call_{self._counter}", chosen.tool, chosen.arguments)]
        else:
            text = chosen.text
        return BackendReply(text=text, tool_calls=calls, usage=_usage(request, text, calls))


def _usage(request: Request, text: str, calls: list[ToolCall]) -> Usage:
    chars = len(request.system) + sum(_size(m) for m in request.messages)
    out = len(text) + sum(len(json.dumps(c.arguments)) for c in calls)
    return Usage(input_tokens=chars // 4, cached_input_tokens=0, output_tokens=20 + out // 4)


def _size(m: Message) -> int:
    return len(m.content) + sum(len(json.dumps(c.arguments)) for c in m.tool_calls)
