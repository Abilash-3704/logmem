# PRD: The hidden cost of raw-log agent memory, and whether background memory fixes it

**Status:** Draft v2 (portfolio framing)
**Date:** 12 Dec 2026
**Starting point:** [The bitter lesson for agent memory](https://hatchery.build/blog/the-bitter-lesson-for-agent-memory) (Hatchery)
**Goal:** A portfolio project that shows research thinking, solid engineering and clear communication

---

## 1. Summary

A short, rigorous study plus a working tool:

1. **Measure** the hidden lookup cost of raw-log agent memory: ~20 seconds per task in the authors' own published logs, growing as history builds up.
2. **Test** whether background memory removes that cost without losing accuracy or going stale when the environment changes.
3. **Ship** a small memory layer, **logmem**, as an MCP server that works in Claude Code or Cursor.
4. **Write it up** honestly, including the dead end that led here.

This is not a claim to a new benchmark or a new memory design. Both areas are crowded (see section 4). The value is a clear question, real numbers on public data, a fair comparison, a usable tool and an honest story.

---

## 2. Key terms

- **Raw-log memory:** everything the agent did is saved word for word. When a task needs past knowledge, the agent searches the log (SQL and full-text search). Nothing is lost, but every lookup costs time. This is the approach the Hatchery post recommends.
- **Background memory:** between tasks, while nobody is waiting, a separate process reads what happened and writes short notes or facts. The next task starts with those notes loaded. It's fast at the start of a task, but notes can miss details or go out of date. Examples: Claude Code auto memory and "Auto Dream", Codex memories, Letta sleep-time compute, the Hatchery post's "dreaming" wiki.
- **Staleness:** memory that was true once but no longer is, e.g. a column that was renamed after the note was written.

---

## 3. Background and what we've found so far

### 3.1 The blog post

[The bitter lesson for agent memory](https://hatchery.build/blog/the-bitter-lesson-for-agent-memory) argues that agents do best by keeping an unedited log and searching it when needed, rather than compressing experience ahead of time. It reports that the raw log matches or beats specialised memory systems on five benchmarks at much lower cost, that it improves as models get smarter, and that background "dreaming" helps weaker models but not the strongest ones. It proposes a cache-and-index layer to reduce latency, but leaves it untested.

Code: [clavia-labs/agent-memory-benchmarks](https://github.com/clavia-labs/agent-memory-benchmarks). Published run logs: [HuggingFace](https://huggingface.co/datasets/clavia-labs/agent-memory-benchmarks).

### 3.2 Dead end: an answer cache (kept in the write-up on purpose)

First hypothesis: cache past answers so repeated questions skip the search. We simulated a **perfect** cache over the authors' real per-question costs:

| Benchmark | Best-case savings | Why |
|---|---|---|
| LongMemEval-S | 0% | Every question has its own history, so nothing repeats |
| BEAM-100K | ~5% at most, ~0–2% in reality | The matched "repeats" were different questions built from the same template |

**Conclusion:** answer caching doesn't help on these benchmarks. Hypothesis dropped.

### 3.3 The finding: raw-log memory has a large, growing lookup cost

In Continual Learning Bench's database-exploration task (40 questions about an unfamiliar SQLite database, scored on using fewer exploratory queries), from the published logs:

| Model | Queries per question: no memory → raw log | Score: no memory → raw log | First step of each question: no memory → raw log |
|---|---|---|---|
| GPT-6 Luna | 5.8 → 3.1 | 0.17 → 0.36 | ~2s → ~25s |
| GPT-6.1 Terra | 7.5 → 2.3 | 0.26 → 0.72 | ~2s → ~24s |
| GPT-6.1 Sol | 5.6 → 1.9 | 0.35 → 0.72 | ~3s → ~22s |

- Memory roughly triples efficiency and doubles the score.
- But each question's first step goes from ~2–3s to ~22–25s: **60–75% of each question's time**.
- It **grows with history**. Terra goes from 15.5s (questions 1–10) to 31.1s (questions 31–40), and Luna from 18.9s to 32.4s.
- **Caveat:** memory-tool calls aren't recorded in the logs, so the ~20s is inferred from step timing. Milestone 1 confirms it with direct logging.

### 3.4 A second benchmark with high knowledge reuse: BIRD

The answer cache failed because benchmark questions rarely repeat. What memory *can* speed up is reuse of **knowledge about the environment**: different questions about the same database keep needing the same tables, columns and joins.

[BIRD](https://bird-bench.github.io) is a widely used text-to-SQL benchmark. Its Mini-Dev set has 500 questions across 11 databases, each with its correct SQL. We checked, per database and in order, how much of each question's SQL was already used by an earlier question on the same database:

| What a question needs | Already used by an earlier question |
|---|---|
| Tables | 96% |
| Columns | 85% |
| Every table, column and join | 56% of questions |

- Reuse **grows over each database's sequence**: column reuse rises from 65% (first quarter of questions) to 95% (last quarter).
- Questions stay within a small part of each schema. For example, `european_football_2` has 199 columns, but its 31 questions touch only 68.

**Conclusion:** BIRD gives a memory a lot to reuse, unlike LongMemEval and BEAM. This shows reuse is *possible*, not that an agent will actually be faster. Only real runs show that.

**Setup choice:** BIRD normally gives the model the full database layout in the prompt. To test memory, we **hide the layout and make the agent explore with queries**, as in CL-bench. This matches large real-world databases where the layout doesn't fit in a prompt, and the write-up must state it clearly.

---

## 4. Related work (positioning, honestly)

| Area | Existing work | How this project relates |
|---|---|---|
| Background memory in products | Claude Code auto memory and Auto Dream, Codex memories, GitHub Copilot agentic memory (with validity checks) | We test this design against the raw log on a public task |
| Memory reuse for SQL agents | AgentSM: 25% fewer tokens, 35% shorter trajectories on Spider 2.0 | Similar idea; we measure it against the raw log on time and staleness |
| Latency and cost in memory benchmarks | DolphinBench (requires cost and latency alongside accuracy), AMA-Bench (splits memory construction vs. retrieval time), serving-cost studies of Mem0 and others | We use the same kinds of measurements, on the blog's own task and logs |
| Staleness and environment change | EvoArena, STALE, StaleBench, MEME, LEDGER, work on memory under silent environment drift | We measure staleness at the benchmark's database layout change |

**Our angle:** a reproduction plus a finding on one well-known result (Hatchery's raw-log memory), a fair test of the obvious fix, and a usable tool. It is narrow, honest and checkable.

---

## 5. What we're building

### 5.1 The study (main deliverable)

Four memory setups, compared on the same task, models and prompts:

| # | Setup | Represents |
|---|---|---|
| 1 | No memory | Lower bound |
| 2 | Raw log | The Hatchery approach (reuses its open-source `sessions` library) |
| 3 | Fact sheet, no checks | Simple background memory (Claude Code / Codex style) |
| 4 | logmem | Fact sheet + index fallback + stale-fact checks |

**Measured for each:** score, exploratory queries per task, time per task, memory time (logged directly), first-step time across questions 1–40, cost (during the task vs. background), and stale-query errors after the schema change.

**Tasks:**
1. CL-bench `database_exploration`: the blog's own task, with published baseline logs.
2. BIRD Mini-Dev in exploration mode: layout hidden, questions for one database fed in sequence, graded automatically by running the SQL. Start with 2–3 databases to keep costs low, then expand.
3. CL-bench `codebase_adaptation` if time allows.
**Models:** at least one cheap and one strong model, plus one Claude model.
**Runs:** 5 per setup and model, with question order shuffled.

### 5.2 logmem (the tool)

A small, readable memory layer, usable as an MCP server in Claude Code or Cursor:

- **Raw log (L2):** every session saved verbatim in SQLite, searchable with full-text search and read-only SQL.
- **Fact sheet (L0):** after each task, a background step saves the facts the agent actually used. Each fact links to its source in the log, and the sheet has a fixed size: at most 40 facts and 1,500 tokens, least-used facts evicted first (starting limits; a 750 / 1,500 / 3,000-token check runs on Luna). Loaded at the start of the next task.
- **Index (L1):** short pointers into the log for questions the sheet doesn't cover.
- **Stale-fact checks:** a fact is dropped when newer log entries contradict it, or when using it causes a query error or an empty result. The agent then falls back to the log. All three triggers (contradicting newer entry, query error, empty result) are implemented and tested.
- **Tools:** `recall`, `search`, `query`, `describe`.

### 5.3 The write-up

A blog post and README that tell the full story: the answer-cache dead end, the hidden-cost finding, the comparison results and the limits. Lead with one chart and three sentences.

### 5.4 Optional: an open-source contribution

Contribute raw-log memory with first-step timing to an existing benchmark (e.g. DolphinBench or EvoArena) as a pull request.

---

## 6. Why this is a strong portfolio project

- **Research thinking:** a hypothesis killed with data, then a better one found in published logs.
- **Engineering:** a fair test harness, timing instrumentation, a working MCP tool.
- **Communication:** a clear narrative, one strong chart, honest limits.
- **Credibility:** built on public benchmarks and published logs, so anyone can check the numbers.

---

## 7. Goals and non-goals

**Goals**
- Confirm or refute the ~20-second lookup cost with directly logged memory calls.
- A fair comparison of the four setups on score, time, cost and staleness.
- logmem usable in Claude Code or Cursor, with a demo.
- One-command reproduction; code, run logs and analysis public.
- A write-up that includes negative results.

**Non-goals**
- Claiming a new benchmark or a new memory design.
- Competing with Claude Code, Codex, Mem0 or Letta as a product.
- Beating the state of the art on accuracy.

---

## 8. Success criteria

The project succeeds if it produces a clear, reproducible answer, whichever way it goes. For logmem, the target is:

- **Score:** within the run-to-run spread of the raw log.
- **Speed:** first-step time cut by at least 50%, and roughly flat as history grows.
- **Efficiency:** exploratory queries no worse than the raw log.
- **Staleness:** no answers using outdated column names after the schema change.

If logmem misses these, the write-up explains why. That is still a good result.

---

## 9. Plan (about 4–5 weeks part-time)

| Week | Work | Stop or adjust if… |
|---|---|---|
| **1** | Reproduce the raw-log baseline on `database_exploration`; add logging around memory calls; confirm the ~20s | The ~20s is not memory lookup: write up the analysis and stop, or rescope |
| **2** | Own agent loop with a pluggable memory interface; no-memory and raw-log setups; check numbers match the published ones | Results don't match the published baseline |
| **3** | Fact-sheet and logmem setups; staleness measurement; run all comparisons on CL-bench; add the BIRD exploration-mode task and run it on 2–3 databases | logmem loses noticeable score: report it and analyse why |
| **4** | Package logmem as an MCP server; demo in Claude Code or Cursor | — |
| **5** | Charts, README, blog post; optional PR to an existing benchmark | — |

**Cost:** published raw-log runs cost $0.03–$0.27 per 40-question run, so the whole project should cost tens of dollars. API keys are required; no GPU.

---

## 10. Risks and open questions

- **The ~20s may be partly other overhead** (e.g. saving the previous session). Week 1 resolves this.
- **The fact sheet may miss details** and cost score. This is the main thing being measured.
- **One task may not generalise.** BIRD is the second task; add `codebase_adaptation` if time allows, and state the limit clearly if not.
- **Hiding BIRD's layout is our choice**, not the benchmark's standard setup. Critics may call it artificial: justify it in the write-up and report BIRD results as "exploration mode".
- **High reuse in the SQL doesn't guarantee speedups.** The reuse check counts shared tables and columns, not time saved. Real runs decide.
- **Licensing:** check that CL-bench and the blog's code allow building on them.
- **Which task contains the schema change:** confirm in week 1.

---

## 11. References

- Hatchery, *The bitter lesson for agent memory*: https://hatchery.build/blog/the-bitter-lesson-for-agent-memory
- Benchmark code: https://github.com/clavia-labs/agent-memory-benchmarks
- Published run logs: https://huggingface.co/datasets/clavia-labs/agent-memory-benchmarks
- BIRD text-to-SQL benchmark: https://bird-bench.github.io · Mini-Dev data: https://huggingface.co/datasets/birdsql/bird_mini_dev
- StreamBench (agents improving over a sequence of tasks, including BIRD): https://arxiv.org/abs/2406.08747
- AgentSM (memory reuse for SQL agents): https://arxiv.org/abs/2601.15709
- DolphinBench (accuracy, cost and latency together): https://arxiv.org/abs/2609.24971
- AMA-Bench (memory construction vs. retrieval latency): https://arxiv.org/abs/2602.22769
- EvoArena (agents under environment evolution): https://arxiv.org/abs/2606.13681
- STALE (detecting outdated memories): https://arxiv.org/abs/2605.06527
- Memory under silent environment drift: https://arxiv.org/abs/2611.40585
- MemoryAgentBench: https://arxiv.org/abs/2507.05257
- Claude Code memory: https://code.claude.com/docs/en/memory
- Codex memories: https://developers.openai.com/codex/memories
- GitHub Copilot agentic memory: https://github.blog/ai-and-ml/github-copilot/building-an-agentic-memory-system-for-github-copilot/
