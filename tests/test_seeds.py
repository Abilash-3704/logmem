"""The seeds the `run` command uses shuffle Questions within each half only."""

import json
from pathlib import Path

from src.tasks.database_exploration.task import _build_schema_drift_question_sequence

DATA = Path("third_party/continual-learning-bench/data/database_exploration")


def sequence(seed: int):
    pre = json.loads((DATA / "questions.json").read_text())
    post = json.loads((DATA / "questions_post_drift.json").read_text())
    ids = lambda qs: [q["question_id"] for q in qs]  # noqa: E731
    run = _build_schema_drift_question_sequence(
        pre_questions=pre,
        post_questions=post,
        pre_drift_count=20,
        post_drift_count=20,
        seed=42,
        run_index=seed,
    )
    return ids(run[:20]), ids(run[20:]), set(ids(pre[:20])), set(ids(post[:20]))


def test_schema_change_stays_before_question_21_for_every_seed():
    for seed in range(5):
        first, second, pre_ids, post_ids = sequence(seed)
        assert set(first) == pre_ids and set(second) == post_ids


def test_same_seed_same_order_and_different_seeds_differ():
    assert sequence(1)[:2] == sequence(1)[:2]
    assert sequence(1)[0] != sequence(2)[0]
