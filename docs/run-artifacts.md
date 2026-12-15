# Run artifact format

One JSON file per Run, written by `logmem-run` as `runs/<setup>_<model>_seed<N>.json` and read by
`logmem-analyze --artifacts`. Version 1. Times are seconds from the injectable clock; costs are USD.

| Field | Meaning |
|---|---|
| `artifact_type`, `format_version` | `"logmem_run"`, `1` |
| `benchmark`, `memory_setup`, `model_alias`, `model`, `seed` | What was run (`model` is the provider model id) |
| `status` | `complete`, or `aborted_spend_limit` (partial artifact, written when the spending guard stopped the Run) |
| `score`, `accuracy` | From the upstream task result (absent on aborted Runs) |
| `cost_usd` | `{session, background}` totals for the Run |
| `questions[]` | One entry per Question, numbered by position within the Run (1-40) |
| `memory_calls[]` | One entry per memory tool call: `question`, `step`, `tool`, `seconds` (Memory Time) |
| `model_calls[]` | One entry per model call: `phase` (`session` or `background`), `question`, `started_at`, `seconds`, token counts, `cost_usd` |

Each `questions[]` entry has `number`, `first_step_seconds` (First-Step Time, the whole of the first
`respond()`), `first_step_memory_seconds` (Memory Time inside that first step), `memory_seconds`
(over all steps), `exploratory_queries`, `cost_usd` (`{session, background}`), `steps[]`
(`action`, `latency_seconds`, `memory_seconds`, `memory_calls`) and, once merged with the task result,
`reward` and `correct`.

Memory Time is measured directly around each memory tool call, inside the step, so it never
exceeds the step's latency.
