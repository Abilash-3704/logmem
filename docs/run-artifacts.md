# Run artifact format

One JSON file per Run, written by `logmem-run` as `runs/<setup>_<model>_seed<N>.json` and read by
`logmem-analyze --artifacts`. Version 1. Times are seconds from the injectable clock; costs are USD.

| Field | Meaning |
|---|---|
| `artifact_type`, `format_version` | `"logmem_run"`, `1` |
| `benchmark`, `memory_setup`, `model_alias`, `model`, `seed` | What was run (`model` is the provider model id) |
| `code_commit`, `result_cap_chars` | Optional (Runs after the result cap): the repository commit the Run was made with, and the character cap on a single environment result (50,000; a safeguard, the largest result in the first 28 study Runs was 40,760). Earlier Runs have neither and ran uncapped. |
| `status` | `complete`, or `aborted_spend_limit` (partial artifact, written when the spending guard stopped the Run) |
| `score`, `accuracy` | From the upstream task result (absent on aborted Runs) |
| `cost_usd` | `{session, background}` totals for the Run |
| `questions[]` | One entry per Question, numbered by position within the Run (1-40) |
| `memory_calls[]` | One entry per memory tool call: `question`, `step`, `tool`, `seconds` (Memory Time) |
| `model_calls[]` | One entry per model call: `phase` (`session` or `background`), `question`, `started_at`, `seconds`, token counts, `cost_usd` |

Each `questions[]` entry has `number`, `first_step_seconds` (First-Step Time, the whole of the first
`respond()`), `first_step_memory_seconds` (Memory Time inside that first step), `memory_seconds`
(over all steps), `exploratory_queries`, `cost_usd` (`{session, background}`), `steps[]`
(`action`, `latency_seconds`, `memory_seconds`, `memory_calls`, `turns`) and, once merged with the task result,
`reward` and `correct`.

Memory Time is measured directly around each memory tool call, inside the step, so it never
exceeds the step's latency.

## Model turns and memory overhead

`steps[].turns` (added without a version bump; absent in earlier artifacts) lists the step's model
turns in order as `{kind, seconds}`: `seconds` is the model call's latency and `kind` is what the
turn's output was: `memory` (memory tool call), `action` (QUERY or ANSWER) or `nudge` (no tool
call). A step's latency is its turns' latencies plus `memory_seconds`, the tool execution time.

Memory overhead of a step = latency of its `memory` turns + `memory_seconds`. A Question's
memory calls, turns before the first action (the non-`action` turns of step 1) and memory
overhead are derived from this; `logmem-analyze --artifacts` reports block means and the
overhead's share of First-Step Time per setup, with the old measure labelled tool execution time.

Artifacts written before `turns` existed are read by matching `model_calls` (session phase, in
order, per Question) to step latencies: a step owns the shortest run of turns whose latency plus
`memory_seconds` equals its `latency_seconds`; its last turn is the action. Where the extra turns
cannot be told apart from nudges, or the turns do not match, memory overhead is reported as
not computable rather than guessed.

## Fact Sheet Runs

`memory_setup` is `fact-sheet`. Its Background Step calls (always Luna, ADR 0003) are in
`model_calls` with `phase: "background"`, tagged with the `question` whose Session they processed,
and sum into `cost_usd.background` (per Run and per Question), apart from `cost_usd.session`.

## Stale Fact records

`questions[].stale_facts` (added without a version bump; absent in earlier artifacts and in
setups without Facts, i.e. `no-memory`, `icl`, `raw-log`) is `{suspect, dropped, served_stale}`,
lists of Fact ids for that Question's Session:

- `suspect`: Facts made suspect during the Session (logmem only: a query error or empty result
  on a table or column they name). For `fact-sheet` the same trigger is only *recorded* (the agent
  is never told and nothing is hidden), so the control has data for the measure.
- `dropped`: Facts removed by the Session's Background Step (logmem only): contradicted by the
  Session, or suspect and not confirmed. `fact-sheet` never drops or flags a Fact (its Background Step is not told about staleness).
- `served_stale`: Facts shown to the agent in the Session (loaded at its start, or returned by
  `recall`) that the Background Step then found stale (logmem: dropped) or, for `fact-sheet`, that a failed or
  empty query on their names showed stale (a contradiction with no query error is not detectable there).

`logmem-analyze --results` computes Stale Fact errors (Questions 21-40) as the Questions answered
wrongly with a non-empty `served_stale`. A Run whose Questions 21-40 lack `stale_facts` uses the
old proxy (wrong answer with no Exploratory Query) instead.
