import pytest

from logmem_study.analysis import QuestionMetrics, first_step_growth


def metrics(first_step_by_question):
    return [QuestionMetrics(n, 2, s) for n, s in first_step_by_question.items()]


def test_growth_is_fitted_within_each_half_and_never_across_question_21():
    # Q1-20 rises 1s per Question; the Schema Change resets to a high level at Q21 which
    # then rises 0.5s per Question. A fit across Q21 would be dominated by the jump.
    series = {n: 10 + (n - 1) * 1.0 for n in range(1, 21)}
    series |= {n: 100 + (n - 21) * 0.5 for n in range(21, 41)}
    first_half, second_half = first_step_growth(metrics(series))
    assert first_half == pytest.approx(19.0)  # 19 steps of +1.0s
    assert second_half == pytest.approx(9.5)  # 19 steps of +0.5s


def test_growth_uses_the_fitted_line_not_the_endpoints():
    # Noisy but flat on average: endpoints differ by 10s, the fitted trend does not.
    flat = [10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 0, 10, 10]
    series = dict(enumerate(flat, start=1)) | {n: 5.0 for n in range(21, 41)}
    first_half, second_half = first_step_growth(metrics(series))
    assert abs(first_half) < 2.0
    assert second_half == pytest.approx(0.0)
