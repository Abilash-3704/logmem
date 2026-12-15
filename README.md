# logmem

A study of the hidden lookup cost of raw-log agent memory. See docs/spec.md.

Analysis tracer: `uv run logmem-analyze --model terra --setup raw-log`

## Metrics

**Growth in First-Step Time (primary).** First-Step Time is `timing.response_latency_seconds` of the first step of each Question, pooled over Runs and grouped by position (order within the Run, 1-40) into blocks 1-10, 11-20, 21-30 and 31-40. Growth is the difference of block means within each half: mean(11-20) - mean(1-10) and mean(31-40) - mean(21-30). It is never computed across the Q20/Q21 boundary.

**Fitted change over 20 questions (slope x 19) (secondary).** An OLS fit of First-Step Time against position, fitted separately within Q1-20 and Q21-40 and multiplied by 19. It is noisier than the block means and is reported only as a cross-check (Terra raw log: +10.7 s in Q1-20, -0.15 s in Q21-40).

**Question start.** A step starts a new Question when its prompt contains a "Question N/40" header (anywhere in the prompt) with an N different from the previous step's N. The first step after the Schema Change carries a NOTICE paragraph before its header; it is the first step of Question 21, not part of Question 20. Questions are numbered by position within the Run.
