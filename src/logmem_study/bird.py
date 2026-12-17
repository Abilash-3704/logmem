"""BIRD Mini-Dev in Exploration Mode, presented to the harness like a CL-bench task.

Exploration Mode hides the database schema: the agent discovers it with exploratory SQL
(QUERY), and the final ANSWER is a SQL statement graded by execution match (its result set
equals the gold SQL's result set on the same database, BIRD's standard metric). It uses the
same `DatabaseAction` (QUERY / ANSWER) schema, "Question N/total" headers, observations and
regret-based reward as upstream `database_exploration`, so every Memory Setup and the
analysis code work on it unchanged.

Importing this module needs the upstream harness on `sys.path` (see `upstream.py`).
BIRD data is CC-BY-SA-4.0 and is never bundled; see bird/README.md for how to obtain it.
"""

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from src.interface import Observation, Query, TaskAgentBrief, TaskResult
from src.tasks.database_exploration.task import DatabaseAction, DatabaseExploration

BENCHMARK_LABEL = "BIRD Mini-Dev (Exploration Mode)"
MODE = "Exploration Mode"
FIRST_DATABASE = "european_football_2"
# Mini-Dev database with the most Questions other than european_football_2 (see bird/README.md).
SECOND_DATABASE = "formula_1"
GOLD_TIMEOUT_SECONDS = 30

QUESTION_TEMPLATE = """\
Question {question_num}/{total}

{question_text}

You have access to a SQLite database. Its schema is not shown: you must discover it \
by running queries.

You may run up to {budget} exploratory SQL queries to examine the schema and data \
before submitting your final answer. Note: query results are capped at 50 rows. Use \
aggregates, LIMIT, or filters when you need to inspect larger tables.

Actions:
  QUERY  — run a SQL statement (SELECT, .tables, PRAGMA, etc.)
  ANSWER — submit your final answer as one SQL SELECT statement that answers the \
question. It is graded by running it: its result must match the correct result. \
Do NOT submit a value or a description.

Queries used so far this question: {queries_used}/{budget}\
"""

FEEDBACK_CORRECT = "Question {n}: CORRECT!\nExploratory queries used: {q}"
FEEDBACK_INCORRECT = "Question {n}: INCORRECT.\nExploratory queries used: {q}"
FEEDBACK_ENDED = "Question {n}: {why} treated as incorrect."


def database_path(root: Path, db_id: str) -> Path:
    """Locate `<root>/dev_databases/<db_id>/<db_id>.sqlite` in an unpacked Mini-Dev package."""
    path = Path(root) / "dev_databases" / db_id / f"{db_id}.sqlite"
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} not found; obtain the official BIRD Mini-Dev databases (bird/README.md)"
        )
    return path


def load_questions(path: Path, db_id: str, evidence: bool = False) -> list[dict[str, Any]]:
    """Questions of one database from a Mini-Dev SQLite file (.jsonl or .json), in file order.

    BIRD's `evidence` hint is left out unless `evidence` is true: it names real columns and
    tables, so with it Exploration Mode is not schema-blind (see bird/README.md)."""
    text = Path(path).read_text()
    try:
        rows = json.loads(text)
    except json.JSONDecodeError:
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    return [
        {
            "question_id": str(r["question_id"]),
            "question": r["question"]
            + (f"\nHint: {r['evidence']}" if evidence and r.get("evidence") else ""),
            "sql": r["SQL"],
            "difficulty": r.get("difficulty", "unknown"),
        }
        for r in rows
        if r["db_id"] == db_id
    ]


def open_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)


def result_set(conn: sqlite3.Connection, sql: str, timeout: float) -> set[tuple] | None:
    """Rows of `sql` as a set (execution match ignores order and duplicates); None on error."""
    deadline = time.monotonic() + timeout
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
    try:
        return set(conn.execute(sql).fetchall())
    except sqlite3.Error:
        return None
    finally:
        conn.set_progress_handler(None, 0)


def execution_match(conn: sqlite3.Connection, predicted: str, gold: str) -> bool:
    gold_rows = result_set(conn, gold, GOLD_TIMEOUT_SECONDS)
    if gold_rows is None or not predicted.strip():
        return False
    return result_set(conn, predicted, GOLD_TIMEOUT_SECONDS) == gold_rows


class BirdExploration(DatabaseExploration):
    """BIRD Mini-Dev questions for one database in Exploration Mode.

    Reuses upstream's exploratory-query execution, step loop, reward and evaluation; only the
    question source, the prompt, and answer grading (execution match) differ.
    """

    def __init__(
        self,
        db_path: str,
        questions_path: str,
        db_id: str,
        num_instances: int | None = None,
        max_queries_per_question: int = 15,
        seed: int = 42,
        run_index: int | None = None,
        use_evidence: bool = False,
        **_: Any,
    ):
        self.schedule = self.rollout_schedule = None
        self.rollout_schedule_spec = None
        self.variant = None
        self.variant_spec = None
        self.variant_display_name = None
        self._run_index = run_index
        self.db_path = Path(db_path)
        self.questions_path = Path(questions_path)
        self.db_id = db_id
        self.all_questions = load_questions(self.questions_path, db_id, use_evidence)
        self.num_questions = self.num_instances = num_instances or len(self.all_questions)
        self.max_queries_per_question = max_queries_per_question
        self.seed = seed
        self.response_timeout_seconds = 0  # no latency cut-off, as for the CL-bench runs
        self._schema_drift_enabled = False
        self._temp_db_path = None
        self._drift_applied = False
        self._stage_change_notice = None
        self._conn = None
        self.instances = []
        self._current_question_idx = 0
        self._queries_this_question = 0
        self._question_history = []
        self._awaiting_action = False
        self._instance_outcomes = []

    @classmethod
    def setup(cls, *, force: bool = False) -> None:
        raise RuntimeError("BIRD data is not downloaded automatically; see bird/README.md")

    def build_canonical_run_state(self) -> None:
        if self._conn is not None:
            self._conn.close()
        self._conn = open_read_only(self.db_path)
        self.instances = self.all_questions[: self.num_questions]
        self._current_question_idx = 0
        self._queries_this_question = 0
        self._question_history = []
        self._awaiting_action = True
        self._instance_outcomes = []

    def _build_question_query(self) -> Query:
        q = self._current_question()
        number = self._current_question_idx + 1
        prompt = QUESTION_TEMPLATE.format(
            question_num=number,
            total=len(self.instances),
            question_text=q["question"],
            budget=self.max_queries_per_question,
            queries_used=self._queries_this_question,
        )
        return Query(
            prompt=prompt,
            response_schema=DatabaseAction,
            instance_id=q["question_id"],
            instance_index=self._current_question_idx,
            # No db_path here: nothing about the database leaves the task.
            metadata={
                "question_id": q["question_id"],
                "question_num": number,
                "difficulty": q["difficulty"],
                "queries_used": self._queries_this_question,
                "query_budget": self.max_queries_per_question,
                "mode": MODE,
            },
        )

    def _handle_answer(
        self, answer: str, timed_out: bool = False, budget_exceeded: bool = False
    ) -> tuple[Observation, bool]:
        q = self._current_question()
        correct = (
            not timed_out and not budget_exceeded and execution_match(self._conn, answer, q["sql"])
        )
        num_actions = self._queries_this_question + 1
        self._question_history.append(
            {
                "question_id": q["question_id"],
                "question": q["question"],
                "difficulty": q["difficulty"],
                "submitted_answer": answer,
                "ground_truth": q["sql"],
                "correct": correct,
                "num_queries": self._queries_this_question,
                "num_actions": num_actions,
                "regret": float(max(0, num_actions - 1))
                if correct
                else float(self.max_queries_per_question),
                "timed_out": timed_out,
                "budget_exceeded": budget_exceeded,
            }
        )
        n = self._current_question_idx + 1
        if timed_out or budget_exceeded:
            why = "Timed out;" if timed_out else "Query budget exceeded;"
            feedback = FEEDBACK_ENDED.format(n=n, why=why)
        else:
            template = FEEDBACK_CORRECT if correct else FEEDBACK_INCORRECT
            feedback = template.format(n=n, q=self._queries_this_question)
        self._current_question_idx += 1
        self._queries_this_question = 0
        done = self._current_question_idx >= len(self.instances)
        self._awaiting_action = not done
        return Observation(
            content=feedback, instance_complete=True, metadata={"instance_complete": True}
        ), done

    def evaluate(self) -> TaskResult:
        conn, self._conn = self._conn, None
        result = super().evaluate()
        if conn is not None:
            conn.close()
        result.metrics["mode"] = MODE
        result.metrics["benchmark_label"] = BENCHMARK_LABEL
        result.metrics["database"] = self.db_id
        result.summary = f"{BENCHMARK_LABEL}, database {self.db_id}\n{result.summary}"
        return result

    def get_agent_brief(self) -> TaskAgentBrief:
        return TaskAgentBrief(
            objective=(
                "Answer questions about a SQLite database whose schema is hidden, "
                "writing the final answer as SQL, using as few exploratory queries as possible."
            ),
            instance_unit="One natural-language question about the database.",
            reward_definition=(
                "Regret counts only exploratory QUERY steps. A wrong answer uses the full "
                "query budget as regret. Reward is 1 - regret / query_budget."
            ),
            completion_definition=(
                "An instance completes when you submit an answer SQL or exhaust the budget."
            ),
        )

    @property
    def name(self) -> str:
        return "bird_exploration"

    @property
    def description(self) -> str:
        return f"{BENCHMARK_LABEL}: discover a hidden schema, answer in SQL"
