import pytest

from logmem_study.scoregap import QuestionInfo, ScoredQuestion
from logmem_study.validate import format_validation, validate


def run_of(reward: float) -> list[ScoredQuestion]:
    return [ScoredQuestion(n, QuestionInfo(n, "hard", "c"), reward) for n in range(1, 41)]


PUBLISHED = [run_of(r) for r in (0.30, 0.33, 0.37, 0.35, 0.43)]  # sd about 0.051


def test_within_two_published_sds_passes():
    result = validate([run_of(0.33)] * 3, PUBLISHED, spend_usd=0.3)
    assert result.passed and result.inside_published_range
    assert "RESULT: PASS" in format_validation(result, True, "luna")


def test_a_gap_beyond_the_tolerance_fails_and_says_where():
    result = validate([run_of(0.20)] * 5, PUBLISHED)
    assert not result.passed and result.gap == pytest.approx(0.156)
    text = format_validation(result, True, "luna")
    assert "RESULT: GAP" in text and "faithfulness-gap.md" in text


def test_needs_runs_and_a_published_spread():
    with pytest.raises(ValueError):
        validate([], PUBLISHED)
    with pytest.raises(ValueError):
        validate([run_of(0.3)], PUBLISHED[:2])
