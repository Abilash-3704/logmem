# Known faithfulness gap: our Terra raw-log Runs score below Hatchery's

Our `raw-log` Memory Setup on Terra scores about 0.07 below Hatchery's published `tardigrade_sessions`
Terra logs on `database_exploration`. This file records where the gap is and what might cause it.
Findings are measured; causes are hypotheses and are labelled so. No prompts were changed and no
model was called for this analysis.

Reproduce (no model calls; `--cache-dir` holds the published log, fetched by the existing `hf.py`):

    uv run logmem-analyze --score-gap --artifacts runs/terra --model terra --setup raw-log

## Method

- Score of a Run = mean reward over its 40 Questions. The published log reproduces Hatchery's
  per-Run scores exactly: 0.713, 0.730, 0.697, 0.743, 0.732 (mean 0.723, sd 0.018).
- Our artifacts record reward by position, not Question id or difficulty. Upstream's schema-drift
  order is a pure function of the run index (seed 42 plus `run_index`), so `scoregap.question_order`
  recovers it. Check: our seed i serves exactly the same Question ids in the same order as
  published Run i (i = 0, 1, 2), so seeds 0-2 are paired with published Runs 0-2. The published
  log carries ids and difficulty on every instance outcome; category comes from the upstream
  question files, joined on id.
- Difficulty is not informative: all 50 upstream Questions (30 pre-change, 20 post-change) have
  difficulty `hard`. "By difficulty" is one level. Category (36 values, mostly 1-3 Questions
  each) is the finer breakdown available.
- n is small: 3 Runs of ours (sd of Run scores 0.049) against 5 published (sd 0.018).

## Numbers

Overall: ours 0.657 (Runs 0.665, 0.702, 0.605), published 0.723; gap 0.066. Against only the three
paired published Runs (0.713, 0.730, 0.697; mean 0.713) the gap is 0.056. Our Run spread is
nearly three times the published spread.

| Questions | ours | published (5 Runs) | gap | published, Runs 0-2 | gap (paired) |
|---|---|---|---|---|---|
| 1-10 | 0.649 | 0.704 | 0.055 | 0.689 | 0.040 |
| 11-20 | 0.718 | 0.825 | 0.108 | 0.822 | 0.104 |
| 21-30 | 0.529 | 0.616 | 0.087 | 0.542 | 0.013 |
| 31-40 | 0.733 | 0.747 | 0.013 | 0.800 | 0.067 |
| all | 0.657 | 0.723 | 0.066 | 0.713 | 0.056 |

Per-Run block scores are in the tool output. Block gaps are noisy (published block sd 0.05-0.12,
ours 0.02-0.16), and the paired and unpaired views disagree about Questions 21-40, so only the
Questions 11-20 gap (about 0.10 in both views, larger than the Run spread on either side) is
reasonably stable. Questions 11-20 are the last pre-change Questions, so the gap is not tied to
the Schema Change.

By difficulty: single level (`hard`), same as overall.

By category (pooled, ours vs published): the gap concentrates in a few multi-step aggregate
categories, each only 1-3 Questions (so 3-15 Question-Run samples per side), so treat as indicative only:

- g2_review_coverage 0.244 vs 0.853, g2_join_taxn_price 0.244 vs 0.760 (Questions 13 and 15)
- drift_stale_price_advanced 0.533 vs 0.907 (Question 118), g3_join_price_review 0.000 vs 0.360,
  g1_rating_discrepancy 0.622 vs 0.933, g1_cross_category_reviewers 0.000 vs 0.267
- Opposite sign elsewhere: g1_bad_timestamps (ours higher by 0.31), g1_listing_date (+0.17),
  drift_cross_price_verified_softdelete and drift_cross_softdelete_verified (about +0.10), so the
  gap is not uniform.

Questions 13 and 15 alone: ours 0.244 each, published 0.89 and 0.76 (paired Runs). Ours got Q13 and
Q15 wrong in 2 of 3 Runs; published got them right in 5 of 5.

Accuracy and effort (computed ad hoc from the same files, not by the new function): accuracy ours
0.767 vs published 0.850; Exploratory Queries per Question 2.24 vs 2.33. The gap is mostly more
wrong final answers, not fewer queries.

## Suspected causes (hypotheses, not tested)

1. Our own prompts and tool framing. Published `tardigrade_sessions` has an empty system prompt and
   provider-native stateful continuity (`openai_store`, effort `medium`). Our raw-log system
   builds its own prompts, memory tool names (e.g. `memory_list`) and history handling, which can
   change how the model plans multi-step SQL. The affected Questions are exactly the "two-pass /
   nested subquery" ones, where the model's reasoning carry-over between steps matters.
2. Reasoning state across steps. Provider-native stateful mode may keep hidden reasoning between
   calls; a replayed raw log keeps only visible turns. Hypothesis, untested.
3. Memory tool calls adding turns or distracting from the task before the first query.
4. Sampling noise. With 3 Runs and a Run sd of 0.049, a 0.056-0.066 gap is about 1.2-1.3
   standard errors of our mean (0.049/sqrt(3) = 0.028 and 0.018/sqrt(5) = 0.008), so noise alone
   is not excluded. More Runs (cost) would be needed to separate noise from a real shift.

Nothing here has been fixed; the gap is recorded as known. Any reproduction claim should quote it.
