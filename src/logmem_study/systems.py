"""Memory Setups as CL-bench systems, sharing one tool loop inside `respond()`.

Importing this module needs the upstream harness on `sys.path` (see `upstream.py`). Each
system runs its model's tool loop (memory tools, then one QUERY or ANSWER action) per step.
"""

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.interface import (
    ContinualLearningSystem,
    Observation,
    Query,
    Response,
    observation_marks_instance_complete,
)
from src.registry import register_system
from src.usage import UsageEvent

from logmem.background import require_api_key
from logmem_study.analysis import is_question_start
from logmem_study.background import BackgroundStep, build_background_provider
from logmem_study.clock import Clock, SystemClock
from logmem_study.factsheet import FactSheetMemory
from logmem_study.ledger import DEFAULT_LEDGER_PATH, DEFAULT_LIMIT_USD, SpendingGuard
from logmem_study.logmem_setup import LogmemMemory, LogmemV2Memory, logmem_background_config
from logmem_study.memory import (
    MemorySetup,
    NoMemory,
    RawLogMemory,
    action_tools,
    system_prompt,
)
from logmem_study.models import DEFAULT_MODEL, DEFAULT_MODELS_PATH, load_model
from logmem_study.provider import (
    Message,
    OpenAIBackend,
    Phase,
    Provider,
    Request,
)
from logmem_study.rawlog import Turn

MAX_MEMORY_ROUNDS = 12
MAX_NUDGES = 2
NUDGE = "Respond by calling run_sql or answer."
ARTIFACT_TYPE = "logmem_run"
FORMAT_VERSION = 1


MAX_RESULT_CHARS = 50_000  # safeguard; the largest result in 28 finished Runs was 40,760 chars


def cap_result(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    """Cut an oversized environment result before it reaches the model, noting what was omitted.
    The API refuses a single tool result over 10 MB, and one that large is never useful."""
    if len(text) <= limit:
        return text
    cut = text.rfind("\n", limit // 2, limit)
    cut = cut if cut != -1 else limit
    omitted = text[cut:].lstrip("\n")
    rows = omitted.count("\n") + 1
    return f"{text[:cut]}\n[truncated: {rows} rows / {len(omitted)} chars omitted]"


@dataclass
class StepRecord:
    action: str
    latency_seconds: float
    memory_seconds: float
    memory_calls: int
    # One entry per model turn: {"kind": "memory" | "action" | "nudge", "seconds": latency}.
    turns: list[dict[str, Any]] = field(default_factory=list)
    sql: str | None = None  # the statement of a QUERY step (for the silent-staleness metric)


@dataclass
class QuestionRecord:
    number: int
    started_at: str
    steps: list[StepRecord] = field(default_factory=list)


def _turn_kind(tool_calls: list) -> str:
    """What a model turn's output was: an environment action, a memory tool call, or neither."""
    names = {c.name for c in tool_calls}
    if names & {"run_sql", "answer"}:
        return "action"
    return "memory" if names else "nudge"


class MemoryAgentSystem(ContinualLearningSystem):
    """A model with a tool loop and a pluggable Memory Setup. Subclasses pick the Memory Setup."""

    def __init__(
        self,
        memory: MemorySetup,
        provider: Provider,
        clock: Clock,
        name: str | None = None,
        benchmark: str | None = None,
    ) -> None:
        self.benchmark = benchmark  # "bird" changes only the base prompt's answer line
        self.memory = memory
        self.provider = provider
        self.clock = clock
        self._name = name or memory.name
        self._system_prompt = system_prompt(memory, benchmark)
        self._clear()

    # ---- state ----------------------------------------------------------------------

    def _clear(self) -> None:
        self.questions: list[QuestionRecord] = []
        self.memory_calls: list[dict[str, Any]] = []
        self._previous_prompt: str | None = None
        self._messages: list[Message] = []
        self._turns: list[Turn] = []
        self._pending_call_id: str | None = None
        self._feedback: str | None = None
        self._notice = ""  # appended to the agent's next tool result only, not the Raw Log
        self._session_open = False
        self._session_started = ""

    @property
    def name(self) -> str:
        return self._name

    def reset(self) -> None:
        """Memory is empty after reset(): a new Run starts from nothing."""
        self.memory.reset()
        self.provider.calls.clear()
        self._clear()

    # ---- the shared tool loop -------------------------------------------------------

    def respond(self, query: Query) -> Response:
        step_start = self.clock.now()
        calls_before = len(self.provider.calls)
        first_step = self._begin_step(query)
        question = self.questions[-1]
        memory_seconds = 0.0
        memory_calls = 0
        nudges = 0
        rounds = 0
        action: tuple[str, str] | None = None
        turns: list[dict[str, Any]] = []

        while action is None:
            tools = list(action_tools(self.benchmark))
            if rounds < MAX_MEMORY_ROUNDS:
                tools = self.memory.tools() + tools
            reply = self.provider.generate(
                Request(self._system_prompt, self._messages, tools, Phase.SESSION),
                question=question.number,
            )
            self._messages.append(Message("assistant", reply.text, list(reply.tool_calls)))
            turn = {
                "kind": _turn_kind(reply.tool_calls),
                "seconds": self.provider.calls[-1].seconds,
            }
            turns.append(turn)
            if not reply.tool_calls:
                nudges += 1
                if nudges > MAX_NUDGES:
                    action = ("ANSWER", reply.text)
                    self._turn("assistant", f"ANSWER: {reply.text}")
                else:
                    self._messages.append(Message("user", NUDGE))
                continue
            memory_names = {t.name for t in self.memory.tools()}
            for call in reply.tool_calls:
                if call.name in ("run_sql", "answer") and action is None:
                    key, label = ("sql", "QUERY") if call.name == "run_sql" else ("value", "ANSWER")
                    content = str(call.arguments.get(key, ""))
                    action = (label, content)
                    self._pending_call_id = call.id
                    self._turn("assistant", f"{label}: {content}")
                elif call.name in memory_names and action is None:
                    rounds += 1
                    seconds, result = self._timed_memory_call(question.number, call)
                    memory_seconds += seconds
                    memory_calls += 1
                    self._messages.append(Message("tool", result, tool_call_id=call.id))
                else:
                    reason = (
                        "Ignored: one action per step."
                        if call.name in memory_names or call.name in ("run_sql", "answer")
                        else f"Unknown tool {call.name}."
                    )
                    self._messages.append(Message("tool", reason, tool_call_id=call.id))

        latency = self.clock.now() - step_start
        sql = action[1] if action[0] == "QUERY" else None
        question.steps.append(
            StepRecord(action[0], latency, memory_seconds, memory_calls, turns, sql)
        )
        self._record_usage(self.provider.calls[calls_before:])
        return Response(
            action=query.response_schema(action=action[0], content=action[1]),
            metadata={
                "system_type": self._name,
                "memory_seconds": memory_seconds,
                "first_step": first_step,
            },
        )

    def _record_usage(self, records: list) -> None:
        for record in records:
            self.record_usage_event(
                UsageEvent(
                    call_type=record.phase,
                    model=record.model,
                    input_tokens=record.input_tokens,
                    output_tokens=record.output_tokens,
                    cached_input_tokens=record.cached_input_tokens,
                    cost_usd=record.cost_usd,
                    metadata={"question": record.question},
                )
            )

    def _background_provider(self) -> Provider | None:
        return getattr(self.memory, "background_provider", None)

    def _all_calls(self) -> list:
        background = self._background_provider()
        return self.provider.calls + (background.calls if background else [])

    def _begin_step(self, query: Query) -> bool:
        """Add the step's input to the conversation; return whether it starts a Question."""
        starts = not self.questions or is_question_start(query.prompt, self._previous_prompt)
        self._previous_prompt = query.prompt
        if starts:
            self._finish_session()
            self.questions.append(QuestionRecord(len(self.questions) + 1, self.clock.timestamp()))
            self._messages, self._turns = [], []
            self._pending_call_id = None
            self._session_open = True
            self._session_started = self.clock.timestamp()
            hook = getattr(self.memory, "on_question_start", None)
            if hook:
                hook(query, self.questions[-1].number)  # before the Fact Sheet is rendered
            # Rebuilt per Session: a Fact Sheet changes between Sessions.
            self._system_prompt = system_prompt(self.memory, self.benchmark)
            content = query.prompt
        else:
            feedback = self._feedback or (query.feedback.content if query.feedback else None)
            content = cap_result(feedback or query.prompt)
        self._feedback = None
        if self._pending_call_id is not None:
            self._messages.append(Message("tool", content, tool_call_id=self._pending_call_id))
            self._pending_call_id = None
        else:
            self._messages.append(Message("user", content))
        self._turn("user", content)  # the Raw Log keeps the environment's text verbatim
        if self._notice:
            self._messages[-1] = Message(
                self._messages[-1].role,
                f"{content}\n\n{self._notice}",
                tool_call_id=self._messages[-1].tool_call_id,
            )
            self._notice = ""
        return starts

    def _timed_memory_call(self, question: int, call) -> tuple[float, str]:
        """Memory Time is measured directly around the memory tool call."""
        self._turn("tool_call", f"{call.name} {call.arguments}")
        start = self.clock.now()
        try:
            result = self.memory.call(call.name, call.arguments)
        except Exception as exc:  # a broken tool must not break the agent's loop
            result = f"Tool error: {exc!r}"
        seconds = self.clock.now() - start
        self._turn("tool_result", result)
        self.memory_calls.append(
            {
                "question": question,
                "step": len(self.questions[-1].steps) + 1,
                "tool": call.name,
                "seconds": seconds,
            }
        )
        return seconds, result

    # ---- Sessions ------------------------------------------------------------------

    def _turn(self, role: str, content: str) -> None:
        self._turns.append(Turn(role, content, self.clock.timestamp()))

    def observe(self, observation: Observation, next_query: Query | None = None) -> None:
        content = cap_result(observation.content)
        if not observation_marks_instance_complete(observation):
            self._feedback = content
            self._notify_query_result(content)
            return
        self._turn("user", f"FEEDBACK: {content}")
        self._finish_session()

    def _notify_query_result(self, content: str) -> None:
        """Tell a Memory Setup that checks Facts what the live database answered. The CL-bench
        Schema Change notice is not special-cased: only query results are passed on."""
        notify = getattr(self.memory, "observe_query", None)
        last = next((t.content for t in reversed(self._turns) if t.role == "assistant"), "")
        if notify and last.startswith("QUERY: "):
            self._notice = notify(last[len("QUERY: ") :], content) or ""

    def _finish_session(self) -> None:
        """Store the finished Session verbatim in memory (idempotent)."""
        if not self._session_open:
            return
        self._session_open = False
        background = self._background_provider()
        before = len(background.calls) if background else 0
        self.memory.record_session(
            self.questions[-1].number, self._turns, self._session_started, self.clock.timestamp()
        )
        if background:
            self._record_usage(background.calls[before:])  # Background Step cost, tagged apart

    # ---- run artifacts ---------------------------------------------------------------

    def _fact_diagnostics(self) -> dict[str, Any]:
        """Facts kept at the end and proposals the checks rejected (setups with Facts only)."""
        sheet = getattr(self.memory, "sheet", None)
        if sheet is None:
            return {}
        return {
            "fact_diagnostics": {
                "final_facts": [
                    {"id": f.id, "claim": f.claim, "tables": f.tables, "columns": f.columns}
                    for f in sheet.facts.values()
                ],
                "rejections": list(getattr(self.memory, "rejections", [])),
                "evictions": list(getattr(self.memory, "evictions", [])),
                "drops": list(getattr(self.memory, "drops", [])),
                **(
                    {"schema_checks": list(self.memory.schema_checks)}
                    if hasattr(self.memory, "schema_checks")
                    else {}
                ),
            }
        }

    def get_run_artifacts(self) -> dict[str, Any]:
        """Run artifact (format in docs/run-artifacts.md): per-Question times and cost."""
        questions = []
        side = getattr(self.memory, "memory_side_queries", {})
        for q in self.questions:
            calls = [c for c in self._all_calls() if c.question == q.number]
            cost = {
                phase.value: sum(c.cost_usd for c in calls if c.phase == phase.value)
                for phase in Phase
            }
            first = q.steps[0] if q.steps else None
            stale = {r["question"]: r for r in getattr(self.memory, "stale_reports", [])}
            questions.append(
                {
                    "number": q.number,
                    "first_step_seconds": first.latency_seconds if first else 0.0,
                    "first_step_memory_seconds": first.memory_seconds if first else 0.0,
                    "memory_seconds": sum(s.memory_seconds for s in q.steps),
                    "exploratory_queries": sum(1 for s in q.steps if s.action == "QUERY"),
                    **({"memory_side_queries": side[q.number]} if q.number in side else {}),
                    "cost_usd": cost,
                    "steps": [vars(s) for s in q.steps],
                    **({"stale_facts": _stale_entry(stale[q.number])} if q.number in stale else {}),
                    **({"facts_loaded": stale[q.number]["loaded"]} if q.number in stale else {}),
                }
            )
        return {
            **self._fact_diagnostics(),
            "artifact_type": ARTIFACT_TYPE,
            "format_version": FORMAT_VERSION,
            "memory_setup": self.memory.name,
            "model": self.provider.model.model_id,
            "code_commit": _code_commit(),
            "result_cap_chars": MAX_RESULT_CHARS,
            "questions": questions,
            "memory_calls": list(self.memory_calls),
            "model_calls": [c.to_dict() for c in self._all_calls()],
            "cost_usd": {
                phase.value: sum(c.cost_usd for c in self._all_calls() if c.phase == phase.value)
                for phase in Phase
            },
        }


def _code_commit() -> str | None:
    """The commit of this repository the Run was made with (None outside a git checkout)."""
    try:
        done = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def _stale_entry(report: dict[str, Any]) -> dict[str, list[int]]:
    return {k: report[k] for k in ("suspect", "dropped", "served_stale")}


def build_provider(
    model: str,
    clock: Clock,
    ledger: Path = DEFAULT_LEDGER_PATH,
    limit_usd: float = DEFAULT_LIMIT_USD,
    models_path: Path = DEFAULT_MODELS_PATH,
) -> Provider:
    """The real provider: OpenAI behind the spending guard. Needs OPENAI_API_KEY."""
    require_api_key()
    return Provider(
        OpenAIBackend(), load_model(model, models_path), clock, SpendingGuard(ledger, limit_usd)
    )


class _ConfiguredSystem(MemoryAgentSystem):
    """Constructible from plain parameters, as the upstream `clbench` CLI does."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        ledger: str = str(DEFAULT_LEDGER_PATH),
        limit_usd: float = DEFAULT_LIMIT_USD,
        models_path: str = str(DEFAULT_MODELS_PATH),
        provider: Provider | None = None,
        clock: Clock | None = None,
        benchmark: str | None = None,
    ) -> None:
        clock = clock or SystemClock()
        provider = provider or build_provider(
            model, clock, Path(ledger), limit_usd, Path(models_path)
        )
        super().__init__(
            self.make_memory(provider, models_path), provider, clock, benchmark=benchmark
        )

    def make_memory(self, provider: Provider, models_path: str) -> MemorySetup:
        raise NotImplementedError


@register_system("logmem_no_memory")
class NoMemorySystem(_ConfiguredSystem):
    def make_memory(self, provider: Provider, models_path: str) -> MemorySetup:
        return NoMemory()


@register_system("logmem_raw_log")
class RawLogSystem(_ConfiguredSystem):
    def make_memory(self, provider: Provider, models_path: str) -> MemorySetup:
        return RawLogMemory()


@register_system("logmem_fact_sheet")
class FactSheetSystem(_ConfiguredSystem):
    def make_memory(self, provider: Provider, models_path: str) -> MemorySetup:
        background = build_background_provider(provider, models_path=Path(models_path))
        return FactSheetMemory(BackgroundStep(background))


class _FactSheetSized(_ConfiguredSystem):
    """The Fact Sheet with a different token cap: the spec's 750 / 1,500 / 3,000 size check
    (1,500 is plain `fact-sheet`). Luna only."""

    ALLOWED_MODELS = ("luna",)
    MAX_TOKENS = 1500

    def make_memory(self, provider: Provider, models_path: str) -> MemorySetup:
        background = build_background_provider(provider, models_path=Path(models_path))
        return FactSheetMemory(BackgroundStep(background), max_tokens=self.MAX_TOKENS)


@register_system("logmem_fact_sheet_750")
class FactSheet750System(_FactSheetSized):
    MAX_TOKENS = 750


@register_system("logmem_fact_sheet_3000")
class FactSheet3000System(_FactSheetSized):
    MAX_TOKENS = 3000


@register_system("logmem_logmem")
class LogmemSystem(_ConfiguredSystem):
    def make_memory(self, provider: Provider, models_path: str) -> MemorySetup:
        config = logmem_background_config()
        background = build_background_provider(provider, config, Path(models_path))
        return LogmemMemory(BackgroundStep(background, config))


@register_system("logmem_logmem_v2")
class LogmemV2System(_ConfiguredSystem):
    """logmem plus the schema-change re-check (docs/logmem-v2-design.md)."""

    def make_memory(self, provider: Provider, models_path: str) -> MemorySetup:
        config = logmem_background_config()
        background = build_background_provider(provider, config, Path(models_path))
        return LogmemV2Memory(BackgroundStep(background, config))
