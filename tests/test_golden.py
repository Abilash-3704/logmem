"""Golden test: one of Hatchery's published logs, run through the analysis (no network)."""

from pathlib import Path

import pytest

from logmem_study.analysis import analyse_log

FIXTURE = Path(__file__).parent / "fixtures" / "terra_raw_log_database_exploration.json.gz"


@pytest.fixture(scope="module")
def terra_raw_log():
    return analyse_log(FIXTURE)


def test_terra_with_the_raw_log_makes_about_2_3_exploratory_queries_per_question(terra_raw_log):
    assert terra_raw_log.exploratory_queries_per_question == pytest.approx(2.3, abs=0.05)


def test_every_run_has_all_40_questions(terra_raw_log):
    assert terra_raw_log.run_count == 5
    assert [q.number for q in terra_raw_log.questions] == list(range(1, 41))


def test_first_step_time_is_around_25_seconds_not_the_2_3_of_icl(terra_raw_log):
    mean = sum(q.first_step_seconds for q in terra_raw_log.questions) / 40
    assert 20 < mean < 30


def test_first_step_time_grows_within_the_first_half_but_not_across_the_schema_change(
    terra_raw_log,
):
    first_half, second_half = terra_raw_log.first_step_growth
    # Pinned to what the pipeline computes on the published log (fitted change over each half,
    # averaged over the 5 Runs). The hand-computed +5.2s / +4.2s used a different, undocumented
    # definition; see the issue thread.
    assert first_half == pytest.approx(10.7, abs=0.1)
    assert second_half == pytest.approx(-0.15, abs=0.1)
