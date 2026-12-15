import pytest

from logmem_study.analysis import QuestionMetrics, block_means, first_step_growth, fitted_change


def metrics(first_step_by_question):
    return [QuestionMetrics(n, 2, s) for n, s in first_step_by_question.items()]


def test_block_means_are_means_of_questions_1_10_11_20_21_30_31_40():
    series = {n: float((n - 1) // 10) for n in range(1, 41)}
    assert block_means(metrics(series)) == (0.0, 1.0, 2.0, 3.0)


def test_growth_is_the_difference_of_block_means_within_each_half():
    # The Schema Change jumps the level at Q21; growth never spans that boundary.
    series = {n: 10.0 for n in range(1, 11)} | {n: 14.0 for n in range(11, 21)}
    series |= {n: 100.0 for n in range(21, 31)} | {n: 103.0 for n in range(31, 41)}
    first_half, second_half = first_step_growth(metrics(series))
    assert first_half == pytest.approx(4.0)
    assert second_half == pytest.approx(3.0)


def test_fitted_change_is_the_ols_slope_times_19_per_half():
    series = {n: 10 + (n - 1) * 1.0 for n in range(1, 21)}
    series |= {n: 100 + (n - 21) * 0.5 for n in range(21, 41)}
    first_half, second_half = fitted_change(metrics(series))
    assert first_half == pytest.approx(19.0)
    assert second_half == pytest.approx(9.5)


def test_fitted_change_uses_the_fitted_line_not_the_endpoints():
    flat = [10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 10]
    series = dict(enumerate(flat, start=1)) | {n: 5.0 for n in range(21, 41)}
    first_half, second_half = fitted_change(metrics(series))
    assert abs(first_half) < 2.0
    assert second_half == pytest.approx(0.0)
