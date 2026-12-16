"""Score gap on tiny hand-made inputs: block/difficulty slices, join on id, CLI."""

import gzip
import json
from pathlib import Path

import pytest

from logmem_study.cli import main
from logmem_study.scoregap import (
    QuestionInfo,
    ScoredQuestion,
    format_score_gap,
    our_runs,
    published_runs,
    question_order,
    same_sequence,
    score_gap,
)

EASY = QuestionInfo(1, "easy", "a")
HARD = QuestionInfo(2, "hard", "b")


def run(rewards, infos):
    return [ScoredQuestion(i + 1, infos[i % len(infos)], r) for i, r in enumerate(rewards)]


def rows(gap):
    return {(r.group, r.label): r for r in gap}


def test_gap_by_block_and_difficulty():
    # 40 Questions alternating easy/hard
    ours = [run([0.5] * 10 + [1.0] * 30, [EASY, HARD]), run([0.5] * 40, [EASY, HARD])]
    theirs = [run([1.0] * 40, [EASY, HARD])]
    by = rows(score_gap(ours, theirs))
    assert by["overall", "all"].ours.pooled == pytest.approx((0.5 * 10 + 30 + 20) / 80)
    assert by["overall", "all"].gap == pytest.approx(1 - 0.6875)
    assert by["block", "1-10"].gap == pytest.approx(0.5)
    assert by["block", "11-20"].gap == pytest.approx(0.25)
    assert by["difficulty", "easy"].ours.per_run == pytest.approx([0.875, 0.5])
    assert by["difficulty", "hard"].published.pooled == 1.0
    assert by["overall", "all"].ours.run_sd == pytest.approx(0.2651650429)
    assert by["overall", "all"].published.run_sd is None  # one Run: no spread


def test_slice_missing_on_one_side_has_no_gap():
    ours = [run([1.0] * 40, [EASY])]
    theirs = [run([1.0] * 40, [HARD])]
    by = rows(score_gap(ours, theirs))
    assert by["difficulty", "easy"].gap is None and by["difficulty", "hard"].gap is None


def test_question_order_is_deterministic_and_keeps_the_schema_change_boundary():
    pre = [QuestionInfo(i, "hard", "x") for i in range(1, 31)]
    post = [QuestionInfo(i, "hard", "x") for i in range(101, 121)]
    order = question_order(pre, post, 1)
    assert order == question_order(pre, post, 1) != question_order(pre, post, 2)
    assert all(q.question_id <= 30 for q in order[:20])
    assert all(q.question_id > 100 for q in order[20:])


def artifact(seed):
    return {
        "seed": seed,
        "questions": [{"number": n, "reward": 0.5} for n in range(1, 41)],
    }


def log_for(path: Path, order: list[QuestionInfo]):
    outcomes = [
        {
            "instance_index": i,
            "instance_id": str(q.question_id),
            "reward": 1.0,
            "metadata": {"difficulty": q.difficulty},
        }
        for i, q in enumerate(order)
    ]
    with gzip.open(path, "wt") as f:
        json.dump({"run_traces": [{"trace": {"instance_outcomes": outcomes[::-1]}}]}, f)


def test_join_on_question_id_and_matching_sequences(tmp_path):
    pre = [QuestionInfo(i, "hard", f"c{i}") for i in range(1, 31)]
    post = [QuestionInfo(i, "hard", f"c{i}") for i in range(101, 121)]
    ours = our_runs([artifact(0)], pre, post)
    log = tmp_path / "log.json.gz"
    log_for(log, question_order(pre, post, 0))
    published = published_runs(log, {q.question_id: q for q in pre + post})
    assert [q.number for q in published[0]] == list(range(1, 41))  # unscrambled by index
    assert same_sequence(ours, published)
    assert published[0][0].info.category == ours[0][0].info.category
    assert "Same Question sequence for run indices 0-0: True" in format_score_gap(ours, published)


def test_cli_score_gap(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    for name, ids in (
        ("questions.json", range(1, 31)),
        ("questions_post_drift.json", range(101, 121)),
    ):
        (data / name).write_text(
            json.dumps([{"question_id": i, "difficulty": "hard", "category": "c"} for i in ids])
        )
    pre = [QuestionInfo(i, "hard", "c") for i in range(1, 31)]
    post = [QuestionInfo(i, "hard", "c") for i in range(101, 121)]
    arts = tmp_path / "arts"
    arts.mkdir()
    (arts / "a.json").write_text(json.dumps(artifact(0)))
    cache = tmp_path / "cache"
    cache.mkdir()
    log_for(cache / "raw-log_terra.json.gz", question_order(pre, post, 0))
    main(
        ["--score-gap", "--artifacts", str(arts), "--model", "terra", "--setup", "raw-log"]
        + ["--cache-dir", str(cache), "--questions-dir", str(data)]
    )
    out = capsys.readouterr().out
    assert "overall    all" in out and "0.500" in out and "0.057" not in out
    assert "difficulty hard" in out


def test_cli_score_gap_needs_artifacts_and_log():
    with pytest.raises(SystemExit):
        main(["--score-gap"])
