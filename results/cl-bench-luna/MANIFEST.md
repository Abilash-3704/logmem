# CL-bench `database_exploration`, Luna, 7 setups x 5 seeds (35 Runs)

Regenerate every table: `uv run logmem-analyze --report --artifacts results/cl-bench-luna`
(`report.txt`), and the Raw Log check: `uv run logmem-validate --artifacts results/cl-bench-luna
--model luna` (`validate.txt`). Spend recorded for these Runs: $2.156 (one crashed Run's spend
before the crash included; it left no artifact).

Which code produced which Runs:

| Runs | Code | Environment-result cap |
|---|---|---|
| seeds 0-3, all 7 setups (28 Runs) | launched at `4c0cbd7`. Its Run-path code equals `b6c7784` (`git diff b6c7784 2c37e00` touches only `staleness.py` and its test). The artifacts carry no `code_commit` field. | none |
| seed 4: no-memory, raw-log, fact-sheet, fact-sheet-750, fact-sheet-3000, logmem (6 Runs) | `cb38d0d` (recorded in each artifact as `code_commit`) | 50,000 chars (`result_cap_chars`) |
| seed 4: icl (1 Run) | `cb38d0d` (not recorded in the artifact; ICL artifacts gained `code_commit` in `e1f63a6`) | none: the cap reached ICL only in `e1f63a6` |

Why a cap: the first attempt at no-memory seed 4 crashed at Question 20 when the API refused one
tool result of about 31 MB (limit 10 MB). No finished Run had a result over 40,760 chars
(measured by re-running every recorded SQL on the harness's executor). ICL steps recorded no SQL
in these Runs, so ICL silent staleness is not measured here.
