# logmem

A study of the hidden lookup cost of raw-log agent memory. See docs/spec.md.

Analysis tracer: `uv run logmem-analyze --model terra --setup raw-log`

## Metrics

**Growth in First-Step Time (primary).** First-Step Time is `timing.response_latency_seconds` of the first step of each Question, pooled over Runs and grouped by position (order within the Run, 1-40) into blocks 1-10, 11-20, 21-30 and 31-40. Growth is the difference of block means within each half: mean(11-20) - mean(1-10) and mean(31-40) - mean(21-30). It is never computed across the Q20/Q21 boundary.

**Fitted change over 20 questions (slope x 19) (secondary).** An OLS fit of First-Step Time against position, fitted separately within Q1-20 and Q21-40 and multiplied by 19. It is noisier than the block means and is reported only as a cross-check (Terra raw log: +10.7 s in Q1-20, -0.15 s in Q21-40).

**Question start.** A step starts a new Question when its prompt contains a "Question N/40" header (anywhere in the prompt) with an N different from the previous step's N. The first step after the Schema Change carries a NOTICE paragraph before its header; it is the first step of Question 21, not part of Question 20. Questions are numbered by position within the Run.

## Running the Week-1 gate (ticket 3)

Real model calls; never part of the test suite. Needs `git submodule update --init`, `OPENAI_API_KEY`, and the
model prices filled in `config/models.json` (they are `null` on purpose).

    uv run logmem-run --setup raw-log --model terra --runs 3 --limit 2
    uv run logmem-analyze --artifacts runs/
    uv run logmem-analyze --model terra --setup raw-log     # published logs, to compare

`--model` defaults to `luna`. Run i uses seed `first-seed + i`; seed 0 is the benchmark's canonical order and other seeds shuffle
Questions within each half only. The spend limit applies to the whole ledger (`.cache/spend-ledger.json`,
`--ledger` to use another), so it spans runs. Run artifact format: `docs/run-artifacts.md`.
Upstream CL-bench is the submodule `third_party/continual-learning-bench`, pinned at `5f8c50eb`; see `NOTICE`.

## Batch runs and results (ticket 10)

    uv run logmem-batch --dry-run                       # the plan: every registered setup, luna seeds 0-4, sol 0-2
    uv run logmem-batch --limit 18                      # run it; rerun the same command to resume
    uv run logmem-analyze --artifacts runs/ --results --chart runs/first-step.png --chart-model luna

`logmem-batch` runs Memory Setups x models x seeds, seed by seed so every setup gets the same seeds. Setups are
discovered by name: the upstream-registered system `logmem_<name with - as _>` is the setup `<name>`. A finished
(`complete`) artifact is skipped on rerun; aborted or missing ones are redone. It checks the ledger before every Run and
stops cleanly (exit 2) when the guard trips. `icl` (the upstream ICL system) runs on Luna only and is left out of
other models' grids. `--results` prints one row per Benchmark, Memory Setup and model (mean ± sd across complete
Runs; Stale Fact errors are wrong answers in Q21-40 given without any Exploratory Query).

## BIRD Exploration Mode (ticket 11)

A second Benchmark, BIRD Mini-Dev with the schema hidden, in `src/logmem_study/bird.py`. How to obtain
the (CC-BY-SA-4.0) data, the chosen databases and the grading rule: `bird/README.md`.

## logmem as a tool (ticket 13)

An MCP server (`recall`, `search`, `query`, `describe`) and Claude Code hooks: `uvx --from git+https://github.com/Abilash-3704/logmem logmem serve`. Setup for Claude Code and Cursor: `docs/tool.md`.
