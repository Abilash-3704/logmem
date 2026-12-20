# CL-bench database_exploration on Terra (3 seeds x 5 setups)

Setups: raw-log, icl, fact-sheet, logmem, logmem-v2. Seeds 0-2. Model: Terra (session); Background Step on Luna (ADR 0003).
Files: `runs/*.json` (15 artifacts), `report.txt` (`logmem-analyze --report`), `validate.txt` (`logmem-validate --model terra`).

## Provenance
- raw-log seeds 0-2: run 2026-12-16, before the 50,000-char result cap, `code_commit` and SQL recording existed. Their artifacts have no `code_commit`/`result_cap_chars`, and no SQL (so stale-price and prc_v2 tables say "not measured" for raw-log). Session cost $1.308 (ledger `terra-ledger.json`).
- The other 12 runs: code commit `f377bdc1` (result cap 50,000 chars applied, including icl; ICL enabled on Terra/Sol in that commit).
- Pilot (seed 0 of 4 setups) then seeds 1-2 under one ledger (`terra-pilot-ledger.json`): $3.857, which includes one logmem-v2 seed 1 run lost to an API-key spend-limit error (429 `api_key_spend_limit_exceeded`) at Q39; it left no artifact and was rerun after the key limit was raised. Cost of the 12 kept runs from artifacts: about $3.59 (session $3.34 + background $0.25 summed); the lost partial run accounts for the rest of the ledger figure.
- logmem-v2 reads the live schema itself (counted as memory-side queries).

## Caveats
- 3 seeds per setup; sd is from 3 values. The report's 2 x sd screen is rough, not a test.
- Terra raw-log validation: our mean is below published by 0.066 (tolerance 0.036): outside the tolerance, as on Luna the gap sits in Q11-20.
