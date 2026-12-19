# logmem v2, CL-bench `database_exploration`, Luna, 5 seeds

logmem v2 = logmem plus a schema check after the schema-change notice (`docs/logmem-v2-design.md`).
It reads the live database schema itself (one snapshot at the first Question, one after the
notice, plus replays of supporting queries); those reads are counted as memory-side queries in
each artifact (`questions[].memory_side_queries`) and in the report.

Regenerate the comparison with the other setups (includes `results/cl-bench-luna/`):
`uv run logmem-analyze --report --artifacts results/cl-bench-luna results/cl-bench-luna-v2`
(`report.txt`).

| Files | Code | Notes |
|---|---|---|
| `logmem-v2_luna_seed{0..4}.json` | `e56cf3e` (`code_commit` in each artifact; the 50,000-char result cap on) | seed 0 is the smoke rerun that was kept as seed 0; seeds 1-4 the batch |
| `superseded-first-smoke/logmem-v2_luna_seed0.json` | `910b3fa` | first smoke run; two replay drops were wrong (a `sqlite_master` query replayed, a query that used none of the Fact's columns). Fixed in `e56cf3e`. Not part of the results. Not read by `--report` (subdirectory) |

Spend: $0.401 for the five (ledger `.cache/v2-ledger.json`) plus $0.091 for the first smoke run.
Seeds 0-4, Luna, with the Background Step on Luna as for every setup.

Measurement note: Question 103 is the only Question whose grade a stale price changes (the
evaluator accepts a float within max(tolerance, 1%)); see `docs/memory-anchors-old-columns.md`.
