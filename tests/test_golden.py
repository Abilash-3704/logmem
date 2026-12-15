"""Golden test: one of Hatchery's published logs, run through the analysis (no network)."""

from pathlib import Path

import pytest

from logmem_study.analysis import analyse_log

FIXTURE = Path(__file__).parent / "fixtures" / "terra_raw_log_database_exploration.json.gz"


@pytest.fixture(scope="module")
def terra_raw_log():
    return analyse_log(FIXTURE)


def test_terra_with_the_raw_log_makes_2_325_exploratory_queries_per_question(terra_raw_log):
    assert terra_raw_log.exploratory_queries_per_question == pytest.approx(2.325, abs=0.0005)


def test_every_run_has_all_40_questions(terra_raw_log):
    assert terra_raw_log.run_count == 5
    assert [q.number for q in terra_raw_log.questions] == list(range(1, 41))


def test_block_means_of_first_step_time(terra_raw_log):
    expected = (15.5, 20.7, 28.9, 31.1)
    assert terra_raw_log.block_means == pytest.approx(expected, abs=0.05)


def test_growth_within_each_half_from_block_means(terra_raw_log):
    first_half, second_half = terra_raw_log.first_step_growth
    assert first_half == pytest.approx(5.2, abs=0.05)
    assert second_half == pytest.approx(2.3, abs=0.05)


def test_first_step_means_around_the_schema_change_guard_question_start_detection(terra_raw_log):
    by_position = {q.number: q.first_step_seconds for q in terra_raw_log.questions}
    expected = {19: 20.6, 20: 22.8, 21: 24.4, 22: 29.7, 23: 34.7, 24: 36.6}
    for position, seconds in expected.items():
        assert by_position[position] == pytest.approx(seconds, abs=0.05)


def test_fitted_change_over_20_questions_is_secondary_and_pinned(terra_raw_log):
    first_half, second_half = terra_raw_log.fitted_change
    assert first_half == pytest.approx(10.7, abs=0.05)
    assert second_half == pytest.approx(-0.15, abs=0.05)
