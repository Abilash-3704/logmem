# logmem v2: re-check Facts when the schema changes

Status: approved with conditions (below, implemented). The $0 tests pass; the smoke run is next.

## Why

In CL-bench `database_exploration` the schema changes before Question 21. Plain logmem finds out
only when a query errors ("no such table / column", #9) or a later Session
contradicts a Fact. Two things follow, both seen in `results/cl-bench-luna/`:

- `attrs_g3` disappears, but Facts naming it stay on the sheet until some query fails.
- `items_g2.prc` / `prc_usd` do not error: they keep working and keep returning the old
  prices, while the right column is the new `prc_v2`. Nothing fails, so nothing is suspect. In the
  5 Luna runs of logmem, a Fact naming `items_g2.prc` or `prc_usd` was on the sheet at the start
  of 20 of 20 post-change Questions in every run. (Grades barely show this: the evaluator accepts a
  float within max(tolerance, 1%), so a stale price still passes on Questions 101, 105, 114 and 118;
  only Question 103, an exact integer, fails with it. See `docs/memory-anchors-old-columns.md`.)

## What v2 adds (and nothing else)

When a Question's prompt carries the environment's schema-change notice, before that Question
starts and before its Fact Sheet is rendered:

1. **Schema diff ($0).** `PRAGMA table_info` of the live database (path from the Query's
   `metadata["db_path"]`, opened read-only) against the snapshot taken at the previous Question's
   start. Result: tables removed, columns removed, columns added, types changed. "Affected tables"
   are those with any of these.
2. **Re-check every Fact that names an affected table** (by `tables` or a qualified column):
   - names a removed table, or a removed column: **dropped**;
   - a query that supports it (found in the Raw Log at the Fact's recorded turns) is re-run
     on the live database (read-only, 5 s, 50 rows): it now fails, or returns other rows:
     **dropped**;
   - otherwise **kept, with a note** on the Fact: "schema changed since this was recorded:
     items_g2 gained column(s) prc_v2. Verify before relying on it."
3. Every check is recorded in the artifact (`fact_diagnostics.schema_checks`: the diff, each
   Fact's outcome and reason, queries replayed), drops in `drops` with trigger `schema_change`.

Without a notice, or without `db_path` in the metadata (BIRD), v2 is exactly logmem: a test
compares the two Fact Sheet prompts.

## How it catches `items_g2.prc` / `prc_usd` going stale

Q20 start: snapshot has `items_g2(ref_id, ..., prc, prc_usd, ...)`. Q21 start: the notice is in
the prompt, `items_g2` now also has `prc_v2`. The diff marks `items_g2` affected. A Fact such as
"`items_g2.prc_usd` is the price in dollars" does not name a removed column, and its supporting
query (`SELECT prc_usd ...`) returns the same rows (the old column was left as it was). So it is
kept, and the sheet shows it with: `NOTE: schema changed since this was recorded: items_g2
gained column(s) prc_v2. Verify before relying on it.` The agent starts Q21 holding the name of
the new column next to every Fact about that table. No SQL error is needed.

What it cannot do: it does not know `prc` is superseded by `prc_v2`; it only knows the table
gained a column. Every Fact on `items_g2` gets the note (including `main_cat`), and no model
rewrites a Fact.

## Identical to logmem

Background Step (model, prompt, `submit_facts` schema, 300-char / 40-Fact / 1,500-token limits),
the tools (`recall`, `search`, `query`, `describe`), the Fact Sheet header, the suspect/drop rules
(#9), the Raw Log and Index. Notes are shown but not counted against the token limit. Code:
`LogmemV2Memory` subclasses `LogmemMemory` and adds `on_question_start`; the shared change is an
optional hook in `MemoryAgentSystem._begin_step` and `Fact.note` (empty by default).

## Decisions for you

1. **Annotate (recommended) or drop the unverifiable Facts?** Dropping every Fact on an affected
   table makes v2 no better informed than no-memory on `items_g2` (no-memory: 16.8 stale queries
   a run). Annotating keeps true knowledge (join keys) and adds the
   one thing the agent lacks, the new column's name. If you prefer drop, it is a one-line change
   in `Logmem._check_fact`.
2. **Memory reads the live database path from the Query metadata** (read-only, once per
   Question, no agent query budget, no model call). No other setup does this. I think it is a fair
   reading of "check the schema when told it changed", but it is access the others lack, and the
   write-up must say so. The alternative is to get the schema through the agent's own `describe`
   query, which spends its budget and is not reproducible.
3. **A replay that returns other rows drops the Fact** even when the claim is about something
   else (the #9 lesson: over-dropping). It is limited to Facts on affected tables and to queries
   that touch an affected table, and every drop is logged with its reason, so I can check it
   after the smoke run.

## Tests ($0, `tests/test_logmem_v2.py`; scripted fake model, real SQLite, the environment's own
result layout and feedback template)

- notice: Fact on the removed table dropped (trigger `schema_change`, Question number, reason);
  Fact on `items_g2` kept with the `prc_v2` note, shown in the Question's system prompt; Fact on
  an unchanged table untouched; the supporting query was really replayed;
- no notice: Fact Sheet prompt identical to plain logmem's; no drops;
- no `db_path` in the metadata (BIRD): nothing happens;
- replay returning other rows drops the Fact, others kept;
- schema snapshot/diff (added, removed, retyped, table added) and the table parser/replay.

## Plan after approval

1. One Luna smoke run, CL-bench, seed 0 (about $0.07): check the diff, every outcome and
   reason, that no valid Fact was dropped (as for #9), and the note text. Report before more.
2. 5 seeds on Luna (about $0.35): report with the staleness metrics (queries relative to
   no-memory, Questions with a Fact on the sheet, now also Facts carrying a note), `prc_v2` usage,
   and accuracy on Question 103 (the only one a stale price fails), next to fact-sheet and logmem.

## Approved decisions and conditions (implemented)

- Unverifiable Facts are **annotated** with the generic note; no name-similarity rules.
- **v2 reads the schema itself.** It opens the live database read-only (path from the Query
  metadata) at every Question start and replays supporting queries after the notice. The write-up
  must say so. These are **memory-side queries**, counted per Question in the artifact
  (`questions[].memory_side_queries = {schema, replays}`: the table list plus one `PRAGMA
  table_info` per table, and each replay) and reported next to exploratory queries, with a second
  efficiency figure (exploratory + memory-side).
- A replay **drops a Fact only** when it fails with "no such table / column" or returns other rows.
  A timeout or any other error is unverifiable: annotated, the reason recorded in
  `schema_checks[].facts[].verification`.
- Rows compare as an **unordered multiset**; numbers to 6 significant digits, whitespace
  collapsed, NULL equals NULL. A supporting query with `LIMIT` and no `ORDER BY`, a displayed
  result that was truncated (row note or the 50,000-char cap), or one that does not parse
  cleanly is unverifiable. Cells are cut at the column widths the result's rule line gives, so a
  `|` inside a value is not a parsing problem.
- The check records every Fact on the sheet: dropped, annotated, or kept (no affected table).

## Changes after the first smoke run

The first smoke run (one Luna run, seed 0) dropped two Facts wrongly on replay: one because a
`sqlite_master` query in its turns returned the changed DDL, one because a query on a column the
Fact does not name returned other rows. It also made the key catch: `fdbk_g3.ts` became NULL for
85,990 rows (no error, the table still exists) and the replay dropped the Fact. Changes:

- Schema-introspection queries (`sqlite_master`, `PRAGMA`, `.schema`, `.tables`) are never
  replayed.
- A supporting query is replayed only if it uses an affected table **and** at least one of the
  Fact's own columns.
- "Replay returns other rows" still drops.
- One schema snapshot at the first Question and one right after each schema-change notice (not
  at every Question). All reads, and every replay, are still counted per Question as
  memory-side queries.

## Result (5 Luna seeds)

The drops were all valid and the note did what it was built for (agents look at `prc_v2` again),
but answers did not improve; see `docs/memory-anchors-old-columns.md`. Note: an earlier version of
this plan called Questions 101, 103, 105, 114 and 118 "stale-sensitive". Under the evaluator's
tolerance only 103 is.
