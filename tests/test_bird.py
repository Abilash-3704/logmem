"""BIRD Exploration Mode on a tiny hand-made BIRD-style database (no BIRD data is used)."""

import json
import sqlite3

import pytest
from src.interface import Response

from logmem_study.bird import (
    BENCHMARK_LABEL,
    FIRST_DATABASE,
    SECOND_DATABASE,
    BirdExploration,
    DatabaseAction,
    database_path,
)

SCHEMA_WORDS = ["clubs", "club_name", "founded", "CREATE TABLE"]


@pytest.fixture
def task(tmp_path):
    db = tmp_path / "dev_databases" / "toy" / "toy.sqlite"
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
            "db_id": "toy",
            "question": "How many clubs are there?",
            "evidence": "club means a row",
            "SQL": "SELECT COUNT(*) FROM clubs",
            "difficulty": "simple",
        },
        {
            "question_id": 8,
            "db_id": "toy",
            "question": "Which club is the oldest?",
            "evidence": "",
            "SQL": "SELECT club_name FROM clubs ORDER BY founded LIMIT 1",
            "difficulty": "simple",
        },
        {"question_id": 9, "db_id": "other", "question": "Not ours", "SQL": "SELECT 1"},
    ]
    questions.write_text("\n".join(json.dumps(r) for r in rows))
    return BirdExploration(
        db_path=str(database_path(tmp_path, "toy")), questions_path=str(questions), db_id="toy"
    )


def act(task, action, content):
    return task.step(Response(action=DatabaseAction(action=action, content=content)))


def test_questions_arrive_in_sequence_and_only_for_the_chosen_database(task):
    first = task.reset()
    assert first.prompt.startswith("Question 1/2\n\nHow many clubs are there?")
    assert "Hint: club means a row" in first.prompt
    assert (first.instance_id, first.instance_index) == ("7", 0)
    step = act(task, "ANSWER", "SELECT COUNT(*) FROM clubs")
    assert step.next_query.prompt.startswith("Question 2/2\n\nWhich club is the oldest?")
    assert step.next_query.instance_index == 1


def test_schema_never_appears_in_anything_the_agent_sees(task):
    seen = []
    query = task.reset()
    seen += [query.prompt, json.dumps(query.metadata)]
    step = act(task, "ANSWER", "SELECT COUNT(*) FROM clubs")
    seen += [step.observation.content, step.next_query.prompt, json.dumps(step.next_query.metadata)]
    step = act(task, "ANSWER", "SELECT 'nope'")
    seen += [step.observation.content]
    text = "\n".join(seen)
    assert "toy.sqlite" not in text
    for word in SCHEMA_WORDS[1:]:
        assert word not in text
    assert "clubs" not in text.replace("How many clubs are there?", "")


def test_exploratory_queries_do_reveal_the_schema_when_the_agent_asks(task):
    task.reset()
    step = act(task, "QUERY", "PRAGMA table_info(clubs)")
    assert "club_name" in step.observation.content
    assert not step.observation.instance_complete


def test_execution_match_marks_correct_and_incorrect_answers(task):
    task.reset()
    good = act(task, "ANSWER", "select count(1) from clubs")  # different SQL, same result
    assert "CORRECT" in good.observation.content and "INCORRECT" not in good.observation.content
    assert good.instance_outcome.success is True
    bad = act(task, "ANSWER", "SELECT club_name FROM clubs ORDER BY founded DESC LIMIT 1")
    assert "INCORRECT" in bad.observation.content
    assert "SELECT" not in bad.observation.content  # gold SQL is not leaked
    assert bad.instance_outcome.success is False and bad.done
    result = task.evaluate()
    assert result.metrics["accuracy"] == 0.5
    assert result.instance_outcomes[0].reward == 1.0
    assert result.instance_outcomes[1].reward == 0.0


def test_invalid_or_non_select_answers_are_incorrect(task):
    task.reset()
    assert act(task, "ANSWER", "not sql").instance_outcome.success is False
    assert act(task, "ANSWER", "DELETE FROM clubs").instance_outcome.success is False


def test_results_are_labelled_exploration_mode(task):
    task.reset()
    act(task, "ANSWER", "SELECT COUNT(*) FROM clubs")
    act(task, "ANSWER", "SELECT 1")
    result = task.evaluate()
    assert result.metrics["mode"] == "Exploration Mode"
    assert result.metrics["benchmark_label"] == BENCHMARK_LABEL
    assert "Exploration Mode" in result.summary


def test_missing_database_points_to_the_docs(tmp_path):
    with pytest.raises(FileNotFoundError, match="bird/README.md"):
        database_path(tmp_path, "european_football_2")


def test_chosen_databases_are_recorded():
    assert (FIRST_DATABASE, SECOND_DATABASE) == ("european_football_2", "thrombosis_prediction")
