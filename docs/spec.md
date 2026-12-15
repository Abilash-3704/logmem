# Spec: logmem study harness and memory layer

Status: published as https://github.com/Abilash-3704/logmem/issues/1 (ready-for-agent)
Vocabulary: see `GLOSSARY.md`. Decisions: see `docs/adr/`. Background and motivation: `PRD.md`.

## Problem Statement

Raw-log agent memory (the approach recommended by Hatchery's "bitter lesson for agent memory") makes agents much more efficient and accurate on CL-bench `database_exploration`, but Hatchery's published logs suggest it pays a hidden price: the First-Step Time of each Question jumps from ~2–3s to ~22–25s, 60–75% of each Question's time, and appears to grow as the Raw Log grows. The logs do not record memory tool calls, so nobody has confirmed that this time is really memory lookup, and nobody has tested whether background memory (a Fact Sheet written between Sessions) removes the cost without losing score or serving Stale Facts after the Schema Change.

As the researcher, I need a cheap (under $20), reproducible, fair way to measure this on public data, and a small working memory layer that other developers can actually use in Claude Code or Cursor, so the project shows research thinking, solid engineering and honest communication.

## Solution

A single repository containing:

1. **logmem**, a standalone memory layer: a Raw Log of every Session, a fixed-size Fact Sheet written by a Background Step, an Index of short pointers into the Raw Log, and stale-fact checks. It is exposed through four tools (`recall`, `search`, `query`, `describe`) as an MCP server, with Claude Code hooks that ingest each finished Session and load the Fact Sheet at the start of the next.
2. **The study**: five Memory Setups (No Memory, ICL, Raw Log, Fact Sheet, logmem) implemented as systems inside the upstream CL-bench harness, plus a BIRD Exploration Mode task adapter, all measured on score, Exploratory Queries, First-Step Time, Memory Time, cost (during the Session vs. in the Background Step) and Stale Fact errors after the Schema Change.
3. **The analysis**: a pipeline from run artifacts (ours and Hatchery's published logs) to the results tables and charts, with growth in First-Step Time computed separately before and after the Schema Change.
4. A Week-1 confirmation of the ~20s lookup cost using a private timing patch on Hatchery's system, gating the rest of the work.

Everything runs under a hard spending guard, and the test suite costs $0.

## User Stories

### Confirming the finding (Week 1)

1. As the researcher, I want to run Hatchery's raw-log system locally on `database_exploration` with timing around every memory call, so that I can tell whether the ~20s First-Step Time is really memory lookup.
2. As the researcher, I want the timing patch kept private and out of the repository, so that I never redistribute Hatchery's unlicensed code.
3. As the researcher, I want one Run each on GPT-6 Luna and GPT-6.1 Sol in Week 1, so that I confirm the cost on two models while spending as little as possible.
4. As the researcher, I want a clear pass/fail rule (Memory Time explains at least 70% of the extra First-Step Time), so that the Week-1 stop-or-continue decision is not a judgement call.
5. As the researcher, I want the Week-1 spend reported at the end, so that I can cut Sol to only Raw Log and logmem if it exceeded ~$3.

### Running the study

6. As the researcher, I want every Memory Setup to run inside the official CL-bench harness, so that my numbers are directly comparable to Hatchery's published logs.
7. As the researcher, I want to choose Memory Setup, model, Benchmark and seed from one command, so that every Run is reproducible.
8. As the researcher, I want seeds to shuffle Questions only within each half, so that the Schema Change always falls before Question 21.
9. As the researcher, I want the same seeds used across all Memory Setups, so that every setup sees the same Question order.
10. As the researcher, I want memory to carry over from Session to Session within a Run and start empty in each new Run, so that the Run is the unit of comparison.
11. As the researcher, I want Memory Time logged directly around every memory tool call, so that I never have to infer it from step timing again.
12. As the researcher, I want First-Step Time recorded for every Question, so that I can plot it across Questions 1–40.
13. As the researcher, I want cost recorded separately for the Session and the Background Step, so that I can report the true cost of background memory.
14. As the researcher, I want each Run's artifacts written in one stable, documented format, so that the analysis and outside readers can consume them.
15. As the researcher, I want a hard spending guard that stops a Run once total project spend passes $18, so that a looping bug can't exceed my $20 budget.
16. As the researcher, I want debugging and development runs to default to Luna, so that I never burn budget on Sol by accident.
17. As the researcher, I want a separate, manually triggered Validation Run command, so that checking the Raw Log rewrite against published scores never happens as a side effect of running tests.
18. As the researcher, I want the Raw Log rewrite accepted only if its score falls within the run-to-run spread of Hatchery's published runs, so that the comparison baseline is trustworthy.
19. As the researcher, I want ICL run on Luna only as a reference row, so that readers see the strongest published baseline without spending on it across models.
20. As the researcher, I want Luna to get 5 Runs and Sol 3 Runs per Memory Setup, so that the study fits the budget, and I report the spread honestly.

### Fairness between Memory Setups

21. As the researcher, I want the Fact Sheet and logmem setups to share one identical Background Step (same model, prompt and limits), so that any difference between them comes only from the Index and stale-fact checks.
22. As the researcher, I want all Memory Setups to receive the same base agent prompt apart from their memory sections, so that prompt differences don't explain results.
23. As the researcher, I want the Background Step to use Luna in every Run, so that the study stays in budget, and I want that limit stated in the write-up.
24. As the researcher, I want the CL-bench "schema may have changed" notice to get no special handling from any Memory Setup, so that no setup cheats on the benchmark.

### BIRD Exploration Mode

25. As the researcher, I want to run BIRD Mini-Dev with the schema hidden, so that the agent must explore by querying as in CL-bench.
26. As the researcher, I want the Questions for one database fed in sequence within a Run, so that memory can reuse knowledge about that database.
27. As the researcher, I want BIRD answers graded automatically by running the agent's SQL against the gold SQL, so that grading needs no model calls.
28. As the researcher, I want BIRD runs limited to Luna and two databases (`european_football_2` plus the next-largest Mini-Dev database), so that the second Benchmark fits the budget.
29. As the researcher, I want BIRD results labelled "Exploration Mode" everywhere, so that nobody mistakes them for standard BIRD numbers.

### logmem behaviour

30. As an agent using logmem, I want the Fact Sheet loaded at the start of each Session, so that I can skip exploration for things I already learned.
31. As an agent, I want `recall` to search the Fact Sheet and Index and return Facts and pointers into the Raw Log, so that I can find past knowledge quickly.
32. As an agent, I want `recall` with no query to list every Index entry, so that I can browse what memory holds.
33. As an agent, I want `recall` to fall back cleanly with an empty result and a hint to use `search` when nothing matches, so that a miss never breaks my loop.
34. As an agent, I want Index search to match any of my words and match word stems ("reviewed" finds "reviews"), so that I don't have to guess exact wording.
35. As an agent, I want to search the Index by table name and find the past Sessions that used that table, so that I can reuse their queries.
36. As an agent, I want newer Index entries to rank above older ones for the same tables, so that knowledge from after a Schema Change wins.
37. As an agent, I want Index entries whose SQL errored to be marked stale, so that I don't copy broken queries.
38. As an agent, I want `search` to do full-text search over the Raw Log, so that I can find any detail verbatim.
39. As an agent, I want `query` to run read-only SQL over the Raw Log, so that I can ask precise questions of my history.
40. As an agent, I want `describe` to show the Raw Log's table layout and Fact Sheet statistics, so that I can write correct `query` calls.
41. As the researcher, I want `query` to be impossible to use for writes, ATTACH, write-type PRAGMAs or loading extensions, so that the Raw Log can't be corrupted by an agent.
42. As the researcher, I want every Fact linked to the Raw Log entries it came from, and Facts with a missing or nonexistent source rejected, so that Facts are always traceable.
43. As the researcher, I want every table and column a Fact names to have appeared in a successful query in its source Session, and Facts that fail this check rejected, so that invented Facts never reach the sheet.
44. As the researcher, I want the Fact Sheet capped at 40 Facts and 1,500 tokens with least-used Facts evicted first, so that the start-of-Session load stays small and flat as history grows.
45. As the researcher, I want the Fact Sheet size limits configurable, so that I can run the 750 / 1,500 / 3,000-token check on Luna.
46. As an agent using logmem, I want Facts that name a table or column used in a query that errors to be hidden for the rest of the Session, with a message telling me to fall back to the Raw Log, so that I stop relying on a Stale Fact immediately.
47. As an agent using logmem, I want the same to happen when such a query returns an empty result, so that silently wrong Facts are also caught.
48. As the researcher, I want the Background Step to drop Facts that a newer Session contradicts, and to confirm or drop Facts that were hidden during the Session, so that the Fact Sheet heals between Sessions.
49. As the researcher, I want the Fact Sheet setup (#3) to keep Stale Facts under the same conditions that make logmem drop them, so that the difference being measured really exists.
50. As the researcher, I want each Background Step to write one Index entry per Session (a summary of up to 3 lines, the tables and columns used, the SQL run and whether it errored, and a pointer to the Session), so that the Index covers what the Fact Sheet doesn't.

### logmem as a tool

51. As a developer, I want to install logmem with one command and run it as an MCP server, so that I can try it in Claude Code or Cursor in minutes.
52. As a Claude Code user, I want a SessionEnd hook that hands the finished transcript to logmem and runs the Background Step, so that memory updates without my involvement.
53. As a Claude Code user, I want a SessionStart hook that loads the Fact Sheet, so that each conversation starts with what was learned before.
54. As a Cursor user, I want the four tools available even without automatic loading, so that logmem is still useful there.
55. As a developer, I want logmem to have no dependency on the study code, so that I can use it in my own projects.
56. As a developer, I want logmem's code to be small and readable, so that I can understand and adapt it.

### Analysis and write-up support

57. As the researcher, I want one analysis pipeline that reads both my run artifacts and Hatchery's published logs, so that all numbers come from the same code.
58. As the researcher, I want each Question's start detected reliably from the "Question N/40" prompt, so that per-Question metrics are correct.
59. As the researcher, I want growth in First-Step Time computed within each half and never across Question 21, so that the Schema Change doesn't masquerade as history growth.
60. As the researcher, I want the analysis to reproduce the numbers I computed by hand from Hatchery's published logs, so that the findings the project rests on are protected.
61. As the researcher, I want results tables per Benchmark, Memory Setup and model with the run-to-run spread, so that the write-up can report differences honestly.
62. As the researcher, I want the headline chart (First-Step Time across Questions 1–40 per Memory Setup) generated from the pipeline, so that the chart and the tables never disagree.
63. As a reader of the write-up, I want to reproduce every number with one command, so that I can check the claims.
64. As a reader, I want the run logs published (BIRD-derived ones under CC-BY-SA-4.0 in their own folder), so that I can audit the results.

## Implementation Decisions

**Stack and layout**
- Python 3.13 with `uv`, MIT licence. One repository with two parts: the logmem package, which depends on nothing else in the repo, and the study, which imports logmem the same way any other client would. Run artifacts and the write-up live alongside them. BIRD-derived artifacts go in their own folder under CC-BY-SA-4.0. CL-bench's NOTICE is kept. Nothing is derived from Hatchery's unlicensed code (ADR 0001).
- Upstream CL-bench (`pgasawa/continual-learning-bench`, Apache-2.0) is pinned at commit `5f8c50eb` and used as the harness (ADR 0002).

**Provider adapter**
- One thin adapter for OpenAI model calls, which every model call in the study goes through. It records tokens, cost and wall-clock timing for each call, and tags each call as Session or Background Step.
- Tests use a scripted fake model behind this adapter. It is the only fake in the system. It is scripted by situation rather than by prompt text, e.g. "if a memory tool is available, call it first", "if a query errors, retry once", "emit these Facts when asked to write the Fact Sheet".
- An injectable clock supplies all timestamps, so tests never depend on real durations.

**Spending guard**
- A project-wide cost ledger persists across Runs and is fed by the provider adapter. Once cumulative spend passes a configured limit (default $18), it refuses further calls and stops the Run with a clear error. Development commands default to Luna.

**Raw Log (shared by the Raw Log and logmem Memory Setups)**
- SQLite with FTS5. A `sessions` table and a `turns` table (Session id, sequence number, role, content, timestamp) mirror the tool surface of Hatchery's system without copying its code. Tool calls and their results, including SQL errors and empty results, are stored as turns.
- Tools: list, search (full-text), read (one Session) and query (read-only SQL).
- `query` is read-only in two ways: the database connection is opened read-only, and a SQLite authorizer allows only reads. It denies writes, ATTACH, write-type PRAGMAs and extension loading.

**Fact**
- Fields: id, claim text, the tables and columns it names, its source (Session id plus turn range in the Raw Log), created and last-used markers, and a status (active, or suspect for the current Session).

**Fact Sheet**
- At most 40 Facts and 1,500 tokens, whichever limit is hit first. Both limits are configurable. When the sheet is full, the least-used Facts are evicted first. The sheet is rendered into the agent prompt at the start of each Session.

**Background Step (shared by the Fact Sheet and logmem setups)**
- Runs after each Session ends, always on Luna (ADR 0003). Input: the finished Session, the current Fact Sheet and the Index. The model proposes Facts to add, update or drop, plus one Index entry.
- Code then checks every proposed Fact. A Fact is rejected if its source does not resolve to existing Raw Log turns, or if any table or column it names did not appear in a successful query within its source Session.
- One configuration object (model, prompt, limits) is used by both setups, and the fairness tests compare the two directly.
- In the Fact Sheet setup, the Background Step adds and updates Facts but never drops one for being contradicted, and there are no checks during the Session. In logmem, it also drops contradicted Facts and confirms or drops Facts marked suspect during the Session.

**Index (logmem only)**
- One entry per Session: a summary of up to 3 lines, the tables and columns used, the SQL run and whether each query errored, and a pointer to the Session in the Raw Log.
- Search uses full-text search with OR matching and Porter stemming. Ties are broken by recency, newest first, with no knowledge of the Schema Change. Entries whose SQL errored are marked stale.

**Stale-fact checks during a Session (logmem only)**
- When a query errors or returns an empty result, every active Fact that names a table or column used in that query becomes suspect. Suspect Facts are hidden for the rest of the Session, and the tool result tells the agent to fall back to the Raw Log.
- The CL-bench Schema Change notice gets no special handling in any Memory Setup.

**logmem core interface**
- The entry points are: add a finished Session; run the Background Step; render the Fact Sheet for a new Session; and the tools `recall`, `search`, `query` and `describe`.
- `recall(query)` searches the Fact Sheet and the Index and returns Facts plus pointers. Called with an empty query, it lists all Index entries. A miss returns an empty result with a hint to use `search`.
- `describe` returns the Raw Log's table layout and Fact Sheet statistics.
- The MCP server and the Claude Code hooks (SessionStart loads the Fact Sheet; SessionEnd ingests the transcript and runs the Background Step) are thin wrappers over this interface. Cursor gets only the tools.

**Memory Setups as CL-bench systems**
- Five systems: No Memory, ICL (upstream's own system, Luna only), Raw Log, Fact Sheet and logmem. Each is registered with CL-bench and runs its own tool loop inside `respond()`, emitting CL-bench QUERY or ANSWER actions.
- All five share one base agent prompt and one tool loop. Only the memory section of the prompt and the set of memory tools differ.
- Every memory tool call is timed (Memory Time), along with First-Step Time for each Question. Both are written to the Run artifacts with cost per phase.
- Memory is isolated per Run, so systems are safe to run in parallel.

**Run orchestration**
- Seeds 0–4 for Luna and 0–2 for Sol. Questions are shuffled within the pre-change and post-change halves only, the Schema Change stays before Question 21, and the same seeds are used across Memory Setups.
- Validation Runs (checking the Raw Log rewrite against published scores) are a separate, manually triggered command.

**BIRD Exploration Mode adapter**
- Presents BIRD Mini-Dev as a CL-bench-style task. The schema is never shown to the agent, the Questions for one database are fed in sequence, and answers are scored by execution match against the gold SQL.
- Databases come from the official BIRD Mini-Dev package. Two databases, Luna only.

**Analysis pipeline**
- Reads our Run artifacts and Hatchery's published HuggingFace logs into one in-memory model.
- Detects where each Question starts from the "Question N/40" prompt, and computes score, Exploratory Queries per Question, First-Step Time, Memory Time, cost per phase and Stale Fact errors after the Schema Change.
- Growth in First-Step Time is fitted within each half only. It produces the results tables, with run-to-run spread, and the headline chart.

**Week-1 timing patch**
- Applied locally to Hatchery's system and never committed. Only the resulting measurements are kept. 1 Run each on Luna and Sol. The ~20s counts as confirmed if Memory Time explains at least 70% of the extra First-Step Time.

## Testing Decisions

**What makes a good test here**
- Tests check external behaviour at one of three seams, never internal functions. The only fake is the model behind the provider adapter, and it is scripted by situation, not by exact prompt text. Nothing inside logmem is mocked. Real SQLite is used everywhere.
- Tests never assert exact durations. They use the injectable clock and check that timings are recorded and consistent, e.g. Memory Time never exceeds the step time.
- The test suite makes no real model calls and costs $0. Validation Runs are separate and manual.

**Seam A: the CL-bench system boundary** (all five Memory Setups, driven through `respond()` and `reset()`, with two tiny SQLite databases: one before the Schema Change and one after it, with a renamed column)
- Memory carries over from one Session to the next within a Run, and is empty after `reset()` and at the start of a new Run.
- Memory Time and First-Step Time are recorded for every Question, and Memory Time is at most the step time.
- The Background Step writes Facts that appear in the next Session's prompt, for both Fact Sheet and logmem.
- Stale-fact triggers in logmem: a query error, an empty result, and a contradicting newer Session each cause the relevant Fact to be dropped, and the agent falls back to the Raw Log.
- **Control:** under the same three triggers, the Fact Sheet setup keeps the Stale Fact.
- **Fairness:** Fact Sheet and logmem use an identical Background Step configuration (model, prompt, limits), and all setups get the same agent prompt apart from their memory sections.
- The Schema Change notice produces no behaviour difference in any setup beyond what its text causes.
- The spending guard stops a Run once the configured limit is passed.

**Seam B: the logmem core interface**
- Fact Sheet: the limits of 40 Facts and 1,500 tokens are enforced, and least-used Facts are evicted first.
- Code check on Facts: a Fact whose source turns don't exist is rejected, and so is a Fact naming a table or column that never appeared in a successful query in its source Session.
- Index:
  - a miss falls back cleanly with a hint;
  - OR matching and stemming work ("reviewed" finds "reviews");
  - searching by table name finds past Sessions;
  - newer entries rank first for the same tables;
  - entries whose SQL errored are marked stale;
  - `recall` with no query lists all entries.
- `query` is read-only: writes, ATTACH, write-type PRAGMAs and `load_extension` are all refused.
- `describe` returns the table layout and Fact Sheet statistics.
- The MCP server gets one smoke test: it lists the four tools and answers one call.

**Seam C: run artifacts → metrics**
- **Golden test:** one of Hatchery's published `database_exploration` logs is run through the analysis. It must reproduce the hand-computed numbers: Terra with the raw log at ~2.3 Exploratory Queries per Question, and the block means of First-Step Time (15.5 / 20.7 / 28.9 / 31.1s) and the within-half growth from them (+5.2s and +2.3s).
- Question-start detection (a "Question N/40" header anywhere in the prompt, with N different from the previous step's N, so the NOTICE step starts Question 21) is tested directly.
- Growth in First-Step Time is computed as the difference of block means (11-20 minus 1-10, 31-40 minus 21-30) and never across Question 21. The OLS fit ("fitted change over 20 questions (slope x 19)") is secondary.
- Results tables come from small hand-made artifacts with known answers.

**BIRD adapter** (tiny BIRD-style database, two Questions)
- The schema never appears in anything the agent sees.
- Questions arrive in sequence.
- Execution-match scoring marks a correct and an incorrect SQL answer properly.

**Prior art**
- The repository has no existing tests. CL-bench's own test conventions at the pinned commit are the reference style for the systems tests.

## Out of Scope

- Claude models: the budget doesn't allow them, and the write-up states this as a limit.
- GPT-6.1 Terra beyond the published logs.
- CL-bench `codebase_adaptation`.
- More than two BIRD databases, or BIRD on Sol.
- Automatic Fact Sheet loading in Cursor.
- Publishing or committing the Week-1 timing patch, or any code derived from Hatchery's repository.
- The blog post and README narrative. This spec covers the code that produces their numbers and chart.
- The optional open-source pull request to DolphinBench or EvoArena.
- Claiming a new benchmark or memory design, or competing with Claude Code, Codex, Mem0 or Letta as a product.

## Further Notes

- **Budget:** $20 total, with an $18 OpenAI hard limit plus the spending guard. If Week 1 costs more than ~$3, Sol is cut to Raw Log and logmem only.
- **Licences:** CL-bench is Apache-2.0, Hatchery's HuggingFace run logs are MIT, and BIRD is CC-BY-SA-4.0. Hatchery's GitHub code has no licence, so it is read, never copied. The licence of the CL-bench database's source data (Amazon Reviews 2023) is unclear; don't redistribute the database itself.
- **Order of work:** Week 1 is a gate. If the ~20s is not memory lookup, write up the analysis and stop or rescope before building the rest.
