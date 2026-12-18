# BIRD Mini-Dev (Exploration Mode), Luna, 3 seeds (36 Runs)

These files are derived from BIRD (Li et al., 2023; https://bird-bench.github.io/): they contain
BIRD questions' SQL, database contents quoted in Facts, and results. Licensed CC-BY-SA-4.0
(`LICENSE-CC-BY-SA-4.0.txt`, same as `bird/`). The BIRD databases and question files are not
committed.

Regenerate every table: `uv run logmem-analyze --report --artifacts results/bird-luna`
(`report.txt`).

| Variant (benchmark label) | Setups | Runs |
|---|---|---|
| `bird_exploration/european_football_2` (51 Questions, no hint) | no-memory, raw-log, fact-sheet, logmem | 4 x 3 seeds |
| `bird_exploration/formula_1` (66 Questions, no hint) | no-memory, raw-log, fact-sheet, logmem | 4 x 3 seeds |
| `bird_exploration/european_football_2-hint` (`--bird-evidence`) | raw-log, logmem | 2 x 3 seeds |
| `bird_exploration/formula_1-hint` (`--bird-evidence`) | raw-log, logmem | 2 x 3 seeds |

Code: all 36 Runs carry `code_commit` `75f19f0` (HEAD when each batch was launched). It is
`e1f63a6` plus the committed CL-bench artifacts, with no code change, so the Run path is that of
`e1f63a6`. The BIRD report code was added afterwards (`448d607`) and does not affect Runs. The
50,000-character environment-result cap was active (`result_cap_chars`). Seeds 0-2, Luna,
one shared ledger (`.cache/bird-ledger.json`, `--limit 4`), spend $2.257 in total.

Commands: `logmem-batch --benchmark bird --database <db> --bird-root .cache/bird-raw/root
[--bird-evidence] --setups ... --models luna --seeds 0 1 2 --limit 4 --ledger
.cache/bird-ledger.json --out runs/bird`. The Mini-Dev question file was converted from the older
Mini-Dev release (see `bird/README.md`).
