import pytest

from logmem_study.analysis import question_number


def test_question_number_read_from_the_question_n_of_40_prompt():
    assert question_number("Question 7/40\n\nHow many reviews ...") == 7
    assert question_number("Question 40/40\n\nLast one") == 40


def test_prompt_without_a_question_header_is_not_a_question_start():
    assert question_number("Queries used so far this question: 3/15") is None


def test_a_question_mentioned_mid_prompt_is_not_a_start():
    assert question_number("Previously: Question 3/40 was hard") is None


@pytest.mark.parametrize("prompt", ["Question 12/40", "Question 12/40\nbody"])
def test_header_alone_or_with_body_both_detected(prompt):
    assert question_number(prompt) == 12


def test_schema_change_notice_before_the_header_does_not_hide_the_question_start():
    prompt = (
        "NOTICE: The live database schema or contents may have changed.\n\n"
        "Question 21/40\n\nWhat is the median list price?"
    )
    assert question_number(prompt) == 21
