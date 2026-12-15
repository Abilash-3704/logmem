# logmem

A study of the hidden lookup cost of raw-log agent memory. See docs/spec.md.

Analysis tracer: `uv run logmem-analyze --model terra --setup raw-log`

## Metrics

**Growth in First-Step Time (primary).** First-Step Time is `timing.response_latency_seconds` of the first step of each Question, pooled over Runs and grouped by position (order within the Run, 1-40) into blocks 1-10, 11-20, 21-30 and 31-40. Growth is the difference of block means within each half: mean(11-20) - mean(1-10) and mean(31-40) - mean(21-30). It is never computed across the Q20/Q21 boundary.

**Fitted change over 20 questions (slope x 19) (secondary).** An OLS fit of First-Step Time against position, fitted separately within Q1-20 and Q21-40 and multiplied by 19. It is noisier than the block means and is reported only as a cross-check.

**Question start.** A step starts a new Question when its prompt starts with "Question" and its first 40 characters differ from the previous step's prompt. The step carrying the Schema Change NOTICE does not start with "Question", so it stays with Question 20 and the following step starts Question 21.
