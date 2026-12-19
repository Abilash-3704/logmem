# Memory anchors agents to pre-change columns

CL-bench `database_exploration`, Luna, 5 seeds per setup (`results/cl-bench-luna/`,
`results/cl-bench-luna-v2/`). After the Schema Change `items_g2.prc` / `prc_usd` still work but the
right price is `prc_v2`. In the five post-change Questions where a stale price gives another value
(101, 103, 105, 114, 118), queries naming `prc_v2` per Run:

| Setup | `prc_v2` queries per Run |
|---|---|
| no-memory | 9.0 |
| logmem-v2 | 8.2 |
| fact-sheet | 1.2 |
| logmem | 0.4 |
| fact-sheet-3000 | 4.4 (two seeds with 11, three with 0) |
| fact-sheet-750 | 2.8 |
| raw-log | 0.2 |

An agent with no memory explores the live schema again and finds `prc_v2`. An agent that carries
memory of the old schema mostly does not: raw-log, logmem and fact-sheet look at it in 0.2-1.2
queries a Run, and Facts naming `items_g2.prc` or `prc_usd` stay on the sheet for all 20
post-change Questions. Memory anchors the agent to what it learned before the change.

logmem v2's schema-change note ("items_g2 gained column(s) prc_v2. Verify before relying on it.")
restores the looking: 8.2 queries a Run, close to no-memory. It does not improve answers
(accuracy 0.295 against logmem's 0.370, within the run-to-run spread), and stale-column queries stay
at 11.0 a Run against logmem's 7.8.

Caveats. Five seeds, one model. The grade hardly measures this: the evaluator accepts a float
within max(tolerance, 1% of the expected value), so a stale price still passes on 101, 105, 114 and
118; only Question 103 (an exact integer) fails with it, and every setup but icl and
fact-sheet-3000 got it wrong (no-memory, which does use `prc_v2`, too). The behavioural measures
(Facts on the sheet, stale-price queries against no-memory, `prc_v2` usage) are the staleness
evidence; accuracy is not.
