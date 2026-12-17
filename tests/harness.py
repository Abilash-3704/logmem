"""A tiny stand-in for the CL-bench task loop, over real SQLite databases."""

import json
import sqlite3
from pathlib import Path

from src.interface import Observation, Query
from src.tasks.database_exploration.task import DatabaseAction


def make_db(path: Path, column: str) -> Path:
    """A one-table database; the Schema Change is the same table with a renamed column."""
    conn = sqlite3.connect(path)
    conn.execute(f"CREATE TABLE products (id INTEGER, {column} TEXT)")
    conn.execute("INSERT INTO products VALUES (1, 'ukulele')")
    conn.commit()
    conn.close()
    return path


def execute(db: Path, sql: str) -> str:
    conn = sqlite3.connect(db)
    try:
        return str(conn.execute(sql).fetchall())
    except sqlite3.Error as exc:
        return f"SQL error: {exc}"
    finally:
        conn.close()


def run_question(system, db: Path, number: int, notice: str = "", budget: int = 15) -> list[str]:
    """Drive one Question through respond() and observe(); return the actions taken."""
    actions: list[str] = []
    used = 0
    while True:
        prompt = f"{notice}Question {number}/40\n\nWhat is the product name?\nQueries used: {used}"
        response = system.respond(
            Query(prompt, DatabaseAction, instance_id=str(number), instance_index=number - 1)
        )
        action = response.action.action
        actions.append(action)
        if action == "ANSWER":
            system.observe(Observation(f"Question {number}: CORRECT!"))
            return actions
        used += 1
        result = execute(db, response.action.content)
        system.observe(
            Observation(f"Query result ({used}/{budget}):\n{result}", instance_complete=False)
        )


def make_bird(tmp_path: Path, db_id: str = "toy") -> tuple[Path, Path]:
    """A tiny BIRD-style package: (root holding dev_databases/<id>/<id>.sqlite, questions file)."""
    db = tmp_path / "dev_databases" / db_id / f"{db_id}.sqlite"
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE clubs (club_name TEXT, founded INTEGER)")
    conn.executemany("INSERT INTO clubs VALUES (?, ?)", [("Ajax", 1900), ("PSV", 1913)])
    conn.commit()
    conn.close()
    questions = tmp_path / "mini_dev_sqlite.jsonl"
    rows = [
        {
            "question_id": 7,
            "db_id": db_id,
            "question": "How many clubs are there?",
            "evidence": "club means a row",
            "SQL": "SELECT COUNT(*) FROM clubs",
            "difficulty": "simple",
        },
        {
            "question_id": 8,
            "db_id": db_id,
            "question": "Which club is the oldest?",
            "evidence": "",
            "SQL": "SELECT club_name FROM clubs ORDER BY founded LIMIT 1",
            "difficulty": "simple",
        },
        {"question_id": 9, "db_id": "other", "question": "Not ours", "SQL": "SELECT 1"},
    ]
    questions.write_text("\n".join(json.dumps(r) for r in rows))
    return tmp_path, questions
