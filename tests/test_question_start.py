from logmem_study.analysis import Step, is_question_start, per_question_metrics


def step(prompt, latency=1.0, action="QUERY"):
    return Step(prompt=prompt, action=action, latency_seconds=latency)


def test_header_with_a_new_number_is_a_start():
    assert is_question_start("Question 7/40\n\nHow many reviews ...", None)
    assert is_question_start("Question 8/40\n\nHow many reviews ...", "Question 7/40\n\nHow many")


def test_same_number_as_the_previous_step_is_not_a_start():
    prompt = "Question 7/40\n\nHow many reviews are there?\n\nQueries used: 1/15"
    assert not is_question_start(prompt + " more", prompt)


def test_prompt_without_a_header_is_not_a_start():
    assert not is_question_start("Queries used so far this question: 3/15", None)


def test_header_after_a_notice_paragraph_is_found():
    assert is_question_start(
        "NOTICE: schema changed.\n\nQuestion 21/40\n\nQ", "Question 20/40\n\nQ"
    )


def test_notice_plus_header_step_starts_question_21_not_part_of_question_20():
    steps = [
        step("Question 20/40\n\nQ twenty", 25.0),
        step("NOTICE: schema changed.\n\nQuestion 21/40\n\nQ", 22.0),
        step("NOTICE: schema changed.\n\nQuestion 21/40\n\nQ", 4.0),
        step("NOTICE: schema changed.\n\nQuestion 21/40\n\nQ", 3.0, "ANSWER"),
    ]
    metrics = per_question_metrics(steps)
    assert [(m.number, m.first_step_seconds) for m in metrics] == [(1, 25.0), (2, 22.0)]
    assert [m.exploratory_queries for m in metrics] == [1, 2]


def test_position_is_order_within_the_run_not_the_number_in_the_prompt():
    steps = [step("Question 5/40\n\nA", 1.0), step("Question 9/40\n\nB", 2.0)]
    assert [m.number for m in per_question_metrics(steps)] == [1, 2]
