"""A tiny stand-in for the CL-bench task loop, over real SQLite databases."""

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
        prompt = f"{notice}Question {number}/40\n\nWhat is the product name?\nQueries used: {used}/{budget}"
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
