from logmem_study.analysis import Step, per_question_metrics


def step(q, action, secs):
    return Step(prompt=f"Question {q}/40\n\nbody", action=action, latency_seconds=secs)


def test_each_question_gets_exploratory_queries_and_first_step_time():
    steps = [
        step(1, "QUERY", 20.0),
        step(1, "QUERY", 3.0),
        step(1, "ANSWER", 5.0),
        step(2, "ANSWER", 24.0),
    ]
    q1, q2 = per_question_metrics(steps)
    assert (q1.number, q1.exploratory_queries, q1.first_step_seconds) == (1, 2, 20.0)
    assert (q2.number, q2.exploratory_queries, q2.first_step_seconds) == (2, 0, 24.0)


def test_the_final_answer_does_not_count_as_an_exploratory_query():
    (q,) = per_question_metrics([step(1, "ANSWER", 2.0)])
    assert q.exploratory_queries == 0
