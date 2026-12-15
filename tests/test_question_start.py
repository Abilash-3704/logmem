from logmem_study.analysis import Step, is_question_start, per_question_metrics


def step(prompt, latency=1.0, action="QUERY"):
    return Step(prompt=prompt, action=action, latency_seconds=latency)


def test_prompt_starting_with_question_and_new_text_is_a_start():
    assert is_question_start("Question 7/40\n\nHow many reviews ...", None)
    assert is_question_start("Question 8/40\n\nHow many reviews ...", "Question 7/40\n\nHow many")


def test_same_first_40_characters_as_the_previous_step_is_not_a_start():
    prompt = "Question 7/40\n\nHow many reviews are there?\n\nQueries used: 1/15"
    assert not is_question_start(prompt + " more", prompt)


def test_prompt_not_starting_with_question_is_not_a_start():
    assert not is_question_start("Queries used so far this question: 3/15", None)
    assert not is_question_start("Previously: Question 3/40 was hard", None)


def test_schema_change_notice_step_belongs_to_the_previous_question():
    # The step carrying the NOTICE paragraph does not start with "Question", so the next
    # step ("Question 21/40 ...") is the first step of position 21.
    steps = [
        step("Question 20/40\n\nQ twenty", 25.0),
        step("NOTICE: schema changed.\n\nQuestion 21/40\n\nQ", 22.0),
        step("Question 21/40\n\nWhat is the median list price", 4.0),
        step("Question 21/40\n\nWhat is the median list price", 3.0, "ANSWER"),
    ]
    metrics = per_question_metrics(steps)
    assert [(m.number, m.first_step_seconds) for m in metrics] == [(1, 25.0), (2, 4.0)]
    assert [m.exploratory_queries for m in metrics] == [2, 1]


def test_position_is_order_within_the_run_not_the_number_in_the_prompt():
    steps = [step("Question 5/40\n\nA", 1.0), step("Question 9/40\n\nB", 2.0)]
    assert [m.number for m in per_question_metrics(steps)] == [1, 2]
