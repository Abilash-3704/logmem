"""Provider adapter: every model call in the study goes through `Provider`.

It records tokens, cost and timing per call, tags each call as Session or Background Step,
and feeds the spending guard. The model behind it is a `Backend`: the real one talks to OpenAI,
the scripted fake in `fake_model` is the only fake in the system.
"""

import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from logmem_study.clock import Clock
from logmem_study.ledger import SpendingGuard
from logmem_study.models import ModelConfig


class Phase(StrEnum):
    SESSION = "session"
    BACKGROUND = "background"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Message:
    """role is user, assistant or tool. Tool messages answer the assistant call `tool_call_id`."""

    role: str
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None


@dataclass
class Request:
    system: str
    messages: list[Message]
    tools: list[ToolSpec]
    phase: Phase


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int


@dataclass
class BackendReply:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage


class Backend(Protocol):
    def generate(self, request: Request, model: ModelConfig) -> BackendReply: ...


@dataclass
class CallRecord:
    phase: str
    model: str
    question: int | None
    started_at: str
    seconds: float
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_usd: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Provider:
    def __init__(self, backend: Backend, model: ModelConfig, clock: Clock, guard: SpendingGuard):
        self.backend = backend
        self.model = model
        self.clock = clock
        self.guard = guard
        self.calls: list[CallRecord] = []

    def generate(self, request: Request, question: int | None = None) -> BackendReply:
        self.guard.check()
        started_at = self.clock.timestamp()
        start = self.clock.now()
        reply = self.backend.generate(request, self.model)
        seconds = self.clock.now() - start
        u = reply.usage
        cost = self.model.cost(u.input_tokens, u.cached_input_tokens, u.output_tokens)
        self.calls.append(
            CallRecord(
                phase=request.phase.value,
                model=self.model.model_id,
                question=question,
                started_at=started_at,
                seconds=seconds,
                input_tokens=u.input_tokens,
                cached_input_tokens=u.cached_input_tokens,
                output_tokens=u.output_tokens,
                cost_usd=cost,
            )
        )
        self.guard.add(cost)  # raises SpendLimitExceeded once the limit is passed
        return reply


class ProviderError(Exception):
    """The provider failed. Deliberately not a RuntimeError("LLM call failed"): the upstream
    runner would score that as zero credit and carry on; we want the Run to stop."""


def to_responses_input(messages: list[Message]) -> list[dict[str, Any]]:
    """Messages as OpenAI Responses API input items (stateless: the full history is resent)."""
    items: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            items.append(
                {"type": "function_call_output", "call_id": m.tool_call_id, "output": m.content}
            )
            continue
        if m.content:
            items.append({"role": m.role, "content": m.content})
        for call in m.tool_calls:
            items.append(
                {
                    "type": "function_call",
                    "call_id": call.id,
                    "name": call.name,
                    "arguments": json.dumps(call.arguments),
                }
            )
    return items


def from_responses(response: Any) -> BackendReply:
    """Parse an OpenAI Responses API response object."""
    text: list[str] = []
    calls: list[ToolCall] = []
    for item in response.output:
        if item.type == "function_call":
            calls.append(ToolCall(item.call_id, item.name, json.loads(item.arguments or "{}")))
        elif item.type == "message":
            text.extend(p.text for p in item.content if getattr(p, "type", "") == "output_text")
    usage = response.usage
    details = getattr(usage, "input_tokens_details", None)
    return BackendReply(
        text="".join(text),
        tool_calls=calls,
        usage=Usage(
            input_tokens=usage.input_tokens,
            cached_input_tokens=getattr(details, "cached_tokens", 0) or 0,
            output_tokens=usage.output_tokens,
        ),
    )


class OpenAIBackend:
    """The real model. Never constructed in tests; reads OPENAI_API_KEY from the environment."""

    def __init__(self) -> None:
        from openai import OpenAI

        self._client = OpenAI()

    def generate(self, request: Request, model: ModelConfig) -> BackendReply:
        tools = [
            {
                "type": "function",
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in request.tools
        ]
        try:
            response = self._client.responses.create(
                model=model.model_id,
                instructions=request.system,
                input=to_responses_input(request.messages),
                tools=tools,
                reasoning={"effort": model.effort},
                store=False,
            )
        except Exception as exc:
            raise ProviderError(f"OpenAI call failed: {exc}") from exc
        return from_responses(response)
