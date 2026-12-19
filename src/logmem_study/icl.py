"""The upstream ICL system, wired in as a Memory Setup named `icl` (any model alias).

ICL has no memory tools and no Raw Log: the whole interaction history sits in the context window
and the oldest turns are dropped when it fills. This subclass runs the upstream `ICLSystem`
unchanged and adds what the study needs around it: Luna's prices and the spending guard on every
call, and a Run artifact in the shared format (docs/run-artifacts.md). One step is one model
call, so there are no memory calls and Memory Time is 0. The model's reasoning effort is the
upstream default; the config's `effort` is not applied.

Importing this module needs the upstream harness on `sys.path` (see `upstream.py`).
"""

from dataclasses import dataclass, field, replace
from typing import Any

from src.interface import Observation, Query, Response
from src.registry import register_system
from src.systems.icl.system import ICLSystem

from logmem_study.analysis import is_question_start
from logmem_study.clock import Clock
from logmem_study.provider import Phase, Provider
from logmem_study.systems import (
    ARTIFACT_TYPE,
    FORMAT_VERSION,
    MAX_RESULT_CHARS,
    _code_commit,
    cap_result,
)

ICL_MODELS = ("luna", "terra", "sol")


@dataclass
class _Question:
    number: int
    started_at: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float = 0.0


@register_system("logmem_icl")
class ICLMemorySystem(ICLSystem):
    ALLOWED_MODELS = ICL_MODELS

    def __init__(self, provider: Provider, clock: Clock, provider_mode: str = "auto") -> None:
        if provider.model.alias not in ICL_MODELS:
            raise ValueError(f"the icl Memory Setup does not allow model '{provider.model.alias}'")
        super().__init__(model=provider.model.model_id, name="icl", provider_mode=provider_mode)
        self.provider = provider
        self.clock = clock
        self._study_clear()

    def _study_clear(self) -> None:
        self._questions: list[_Question] = []
        self._calls: list[dict[str, Any]] = []
        self._previous_prompt: str | None = None

    def reset(self) -> None:
        super().reset()
        self._study_clear()

    def respond(self, query: Query) -> Response:
        self.provider.guard.check()
        if not self._questions or is_question_start(query.prompt, self._previous_prompt):
            self._questions.append(_Question(len(self._questions) + 1, self.clock.timestamp()))
        self._previous_prompt = query.prompt
        question = self._questions[-1]
        seen = len(getattr(self, "_usage_events", []))
        started_at = self.clock.timestamp()
        start = self.clock.now()
        response = super().respond(query)
        seconds = self.clock.now() - start
        cost = 0.0
        for event in getattr(self, "_usage_events", [])[seen:]:
            input_tokens = event.input_tokens or 0
            cached = min(event.cached_input_tokens or 0, input_tokens)
            output = event.output_tokens or 0
            call_cost = self.provider.model.cost(input_tokens, cached, output)
            event.cost_usd = call_cost
            cost += call_cost
            self._calls.append(
                {
                    "phase": Phase.SESSION.value,
                    "model": self.provider.model.model_id,
                    "question": question.number,
                    "started_at": started_at,
                    "seconds": seconds,
                    "input_tokens": input_tokens,
                    "cached_input_tokens": cached,
                    "output_tokens": output,
                    "cost_usd": call_cost,
                }
            )
        question.cost_usd += cost
        action = response.action.action
        question.steps.append(
            {
                "action": action,
                "latency_seconds": seconds,
                "memory_seconds": 0.0,
                "memory_calls": 0,
                "turns": [{"kind": "action", "seconds": seconds}],
                "sql": response.action.content if action == "QUERY" else None,
            }
        )
        self.provider.guard.add(cost)  # raises SpendLimitExceeded once the limit is passed
        return response

    def observe(self, observation: Observation, next_query: Query | None = None) -> None:
        """Cap an oversized environment result before it enters the context (same safeguard as the
        other Memory Setups; the first 5 ICL study Runs ran without it)."""
        capped = replace(observation, content=cap_result(observation.content))
        super().observe(capped, next_query)

    def get_run_artifacts(self) -> dict[str, Any]:
        questions = []
        for q in self._questions:
            first = q.steps[0] if q.steps else None
            questions.append(
                {
                    "number": q.number,
                    "first_step_seconds": first["latency_seconds"] if first else 0.0,
                    "first_step_memory_seconds": 0.0,
                    "memory_seconds": 0.0,
                    "exploratory_queries": sum(1 for s in q.steps if s["action"] == "QUERY"),
                    "cost_usd": {"session": q.cost_usd, "background": 0.0},
                    "steps": q.steps,
                }
            )
        return {
            "artifact_type": ARTIFACT_TYPE,
            "format_version": FORMAT_VERSION,
            "memory_setup": "icl",
            "model": self.provider.model.model_id,
            "code_commit": _code_commit(),
            "result_cap_chars": MAX_RESULT_CHARS,
            "questions": questions,
            "memory_calls": [],
            "model_calls": list(self._calls),
            "cost_usd": {
                "session": sum(c["cost_usd"] for c in self._calls),
                "background": 0.0,
            },
            "icl": {
                "truncation_count": self.truncation_count,
                "has_truncated": self.has_truncated_flag,
            },
        }
