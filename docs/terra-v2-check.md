# Terra check: is logmem-v2's advantage real, and why does every setup fail Question 103?

**Conclusion: v2 does not measurably improve accuracy. The pre-change gap between v2 and logmem (+0.117 before the schema change, where the two are identical in design) shows the noise level of a 3-seed comparison.**

Data: `results/cl-bench-terra/` (5 setups x 3 seeds on Terra). Regenerate with
`uv run logmem-analyze --report --artifacts results/cl-bench-terra/runs`. All numbers below are from that report; $0 analysis.

## 1. Where logmem-v2 beats logmem

logmem-v2 behaves like logmem before the schema-change notice, so the Q1-20 gap between them is run-to-run noise.

| | Q1-20 accuracy | Q21-40 accuracy | Q1-20 score | Q21-40 score |
|---|---|---|---|---|
| logmem | 0.783 | 0.533 | 0.598 | 0.377 |
| logmem-v2 | 0.900 | 0.583 | 0.673 | 0.418 |
| difference (per seed) | +0.117 (0.00, +0.25, +0.10) | +0.050 (+0.15, 0, 0) | +0.076 | +0.041 |
| fact-sheet | 0.833 | 0.500 | 0.604 | 0.358 |

The v2 advantage is **not concentrated in Q21-40**: the gap before the change (+0.117) is larger than after it (+0.050), and
the post-change gap comes from one seed. The pre-change gap shows the noise level is at least this large with 3 seeds, so
the overall v2-over-logmem difference in accuracy (0.742 vs 0.658) is mostly not attributable to the schema-change check.
Every memory setup falls sharply after the change (fact-sheet -0.33, logmem -0.25, v2 -0.32 in accuracy), while raw-log (-0.03) and icl (-0.10) hold up.

## 2. Q21-40 Questions where v2 and logmem disagree

Six where only v2 is right, three where only logmem is right (net +3 Questions over 3 seeds, +0.025 accuracy).
Annotated Facts were on the sheet for all of them (10-12 of 14-19 loaded Facts were annotated at the notice, as on every post-change
Question). prc_v2 was queried in only one of the nine (Q21 of seed 0, by both setups; logmem right, v2 wrong). In the six v2 wins neither setup queried prc_v2, and 4 of 6 do not
touch a price column at all. So the wins are not explained by the annotation steering the agent to prc_v2.
Counts of annotated Facts assume the Fact ids annotated at the notice are the ones still loaded later.

## 3. Run completeness

All 3 logmem-v2 runs are `complete`, 40 Questions each, code commit `f377bdc`. Seed 1 was rerun: the first attempt died at Q39 on an API-key
spend limit (HTTP 429 `api_key_spend_limit_exceeded`), left no artifact, and was rerun from scratch after the limit was raised.
The kept seed-1 artifact is a single uninterrupted run (model-call timestamps 16:48-17:01 UTC on 2026-12-19, one contiguous span). Nothing partial is mixed in. The lost attempt's cost
(about $0.32) is in the ledger ($3.857) but not in the artifacts.

## 4. Question 103 on Terra

Gold = 1049: `COUNT(*) FROM items_g2 WHERE prc_v2 >= 1.15 * AVG(prc_v2 where > 0)`. Over the whole table (the gold does not filter to electronics).
On the drifted database, the same query on other columns gives: `prc` 1035 (the stale column), `prc_usd` 1370 (dollars), `prc_v2` 1049.
The artifacts do not record final answers, so this is read from the SQL. In the 12 memory/ICL runs the last threshold queries used `prc` (11 runs) or `prc_usd` (1 run), except that logmem-v2 seed 0 computed all three columns at once.
No run's last query was on `prc_v2` alone: a wrong column, not a unit error. Ten runs had no category filter (a `prc` count would be 1035);
fact-sheet seed 1 filtered to electronics through the taxonomy table, and logmem seed 1 also computed a `main_cat='All Electronics'` variant, so those differ further.
Several runs looked at `prc_v2` and still answered from `prc`: fact-sheet seeds 0 and 1, logmem seed 0 (min/max/avg of prc_v2), and logmem-v2 seed 0, which computed
`answer_prc`, `answer_usd` and `answer_v2` in one query, saw the three counts and still failed. (That run's final answer was not recorded.)
Raw-log runs have no SQL recorded, so their cause is unknown. Because 1035 differs from 1049 by 14 and integers are graded exactly, a stale-column answer fails.

## 5. Drop from before to after the schema change, with raw-log as difficulty control

Terra, accuracy Q1-20 to Q21-40 (`results/charts/drops-before-after.txt`):

| setup | drop | minus raw-log's drop | vs 2 x larger sd |
|---|---|---|---|
| raw-log | 0.033 | control | |
| icl | 0.100 | +0.067 | within spread |
| fact-sheet | 0.333 | +0.300 | beyond spread |
| logmem | 0.250 | +0.217 | beyond spread |
| logmem-v2 | 0.317 | +0.283 | within spread (bar 0.289, borderline) |

So fact-sheet and logmem lose clearly more than raw-log after the change, v2 loses as much as they do, and the variation among the three is inside the noise. On Luna (5 seeds) no setup's drop differs from raw-log's beyond the spread, including no-memory (+0.060).
