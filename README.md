# logmem: what agent memory costs, and when it breaks

A small, reproducible study of agent memory for agents that work in the same environment again and again, plus **logmem**, a memory layer you can plug into an agent over MCP.

It starts from Hatchery's post [The bitter lesson for agent memory](https://hatchery.build/blog/the-bitter-lesson-for-agent-memory), which argues that agents should keep a raw, unedited log of what happened and search it when needed, instead of compressing experience into notes ahead of time. This project measures what that costs in time, tests whether a compact "fact sheet" can remove the cost, and checks what happens to each kind of memory when the environment changes.

![Accuracy against first-step time on Terra](results/charts/accuracy-vs-first-step-terra.png)

## Results in brief

On Continual Learning Bench's database task (40 questions about an unfamiliar SQLite database, whose schema changes at question 21):

1. **Raw-log memory has a hidden cost: a slow start to every question.** Before acting, the agent makes 3–10 memory searches. On Terra, that takes 65–77% of each question's first step: about 9–13 s, against about 1 s with no memory. Running the search tool itself takes about 0.01 s. The time goes to the model's turns that issue the searches.
2. **A compact fact sheet removes most of that cost.** Each question starts about 5–6× faster, and runs cost less.
3. **Compressed memory works until the environment changes, then it collapses.** On Terra, the fact sheet and logmem match the raw log's accuracy before the schema change, then lose 0.25–0.33 accuracy after it. The raw log loses 0.03.
4. **The obvious fix doesn't restore accuracy.** logmem v2 re-checks facts when the schema changes. It catches some silently stale facts, but it does not measurably improve accuracy.
5. **Memory only pays off when exploring is expensive.** On BIRD, where schemas are readable, memory added time and did not change accuracy.

Speed against robustness is the real trade-off, more than speed against accuracy.

## The memory setups

Every setup uses the same agent, model, prompts and harness. Only the memory differs.

| Setup | Before a question | During a question | After a question |
|---|---|---|---|
| **No memory** | Nothing | No memory tools | Nothing saved |
| **Raw log** | Nothing | Search and read past sessions (`list`, `search`, `read`, `query`) | Session saved word for word |
| **ICL** | All earlier sessions pasted into the prompt | No memory tools | Session added to the prompt |
| **Fact sheet** | A short sheet of facts (1,500 tokens; 750 and 3,000 tested on Luna) | No memory tools | A background model call writes facts from the session |
| **logmem** | The same fact sheet | Index lookup, with the raw log as a fallback | Same background step, plus checks that drop a fact when a query on it fails |
| **logmem v2** | logmem, plus a re-check of facts when the schema changes | As logmem | As logmem |

The fact sheet and logmem share one background step (same model, prompt and limits), so any difference between them comes from the index and the checks.

## Results

### Terra (GPT-6.1 Terra, 3 seeds)

| Setup | Accuracy | Score | Exploratory queries per question | First step, mean | Cost per run |
|---|---|---|---|---|---|
| ICL | 0.883 ± 0.014 | 0.771 | 2.0 | ~4.5 s | $0.24 |
| Raw log | 0.767 ± 0.063 | 0.657 | 2.2 | ~10.9 s | $0.44 |
| logmem v2 | 0.742 ± 0.038 | 0.546 | 4.0 | ~2.1 s | $0.33 |
| Fact sheet | 0.667 ± 0.052 | 0.481 | 4.3 | ~1.7 s | $0.30 |
| logmem | 0.658 ± 0.038 | 0.487 | 3.9 | ~2.0 s | $0.31 |

Score is the benchmark's own measure: it rewards correct answers that use fewer exploratory queries. Costs include the background step.

### Before and after the schema change (Terra)

| Setup | Q1–20 accuracy | Q21–40 accuracy | Drop |
|---|---|---|---|
| Raw log (control) | 0.78 | 0.75 | **−0.03** |
| ICL | 0.93 | 0.83 | −0.10 |
| logmem | 0.78 | 0.53 | −0.25 |
| logmem v2 | 0.90 | 0.58 | −0.32 |
| Fact sheet | 0.83 | 0.50 | **−0.33** |

The raw log is the difficulty control: it faced the same post-change questions and barely dropped. The fact sheet's and logmem's drops exceed the raw log's by more than twice the run-to-run spread. v2's drop is borderline.

![Accuracy before and after the schema change, Terra](results/charts/accuracy-before-after-terra.png)

### Luna (GPT-6 Luna, 5 seeds)

| Setup | Accuracy | Exploratory queries per question | First step, Q1–10 → Q31–40 |
|---|---|---|---|
| ICL | 0.780 ± 0.041 | 1.84 | 4.1 → 5.2 s |
| Fact sheet | 0.485 ± 0.159 | 3.69 | 1.4 → 2.0 s |
| Raw log | 0.380 ± 0.102 | 2.60 | 8.6 → 13.3 s |
| logmem | 0.370 ± 0.137 | 3.06 | 2.7 → 3.4 s |
| No memory | 0.330 ± 0.021 | 5.11 | 1.0 → 0.9 s |

On Luna, accuracy is too noisy to separate the memory setups. Only ICL stands out. Every setup, no memory included, drops a similar amount after the schema change, so the collapse on Terra does not show on the weaker model. The timing gap is clear on both models.

![First-step time by question, Terra](results/charts/first-step-time-terra.png)

### What else we found

- **Silent staleness is everywhere in compressed memory.** After the schema change, every fact-sheet and logmem run on Luna (20 of 20) kept outdated price facts on its sheet for all 20 remaining questions. A stale column causes no error, so error-based checks never catch it.
- **Memory anchors agents to the old schema.** After the change, agents without memory found the new price column (`prc_v2`) on their own (9.0 queries per run on Luna). Agents with memory almost never looked at it (raw log 0.2, logmem 0.4, fact sheet 1.2). logmem v2's note restored the looking (8.2), but not the answers.
- **Some silent staleness can be caught automatically.** v2 re-runs the queries behind a fact when the schema changes. It caught facts built on timestamps that had silently become NULL, with no error and the table still present. Across 5 seeds it made no wrong drops.
- **The benchmark hides most staleness from scores.** Its answer tolerance (about 1%) lets a stale price pass on 4 of the 5 price questions. Only Q103 penalises it.
- **Memory helps when exploring is expensive.** CL-bench's tables have obscure names, so with no memory the agent needs 5.1 exploratory queries per question. BIRD's schemas are readable (about 1.9 queries). On BIRD, memory did not change accuracy without the hint, while BIRD's hint added 0.18–0.26.
- **A dead end, kept on purpose.** The first idea was to cache past answers. A simulated perfect cache, run on the published logs, would have saved 0% on LongMemEval and about 0–2% on BEAM, because benchmark questions rarely repeat.

## Reproducing

Requirements: Python 3.13 or 3.14, [uv](https://docs.astral.sh/uv/), and an OpenAI API key for new runs. Every table and chart regenerates from the committed artifacts at no cost.

```sh
git submodule update --init          # CL-bench, pinned at commit 5f8c50eb (the version Hatchery used)
uv sync
uv run pytest                        # $0, no model calls

# Regenerate the reports and charts from committed results ($0)
uv run logmem-analyze --report --artifacts results/cl-bench-luna
uv run logmem-analyze --report --artifacts results/cl-bench-terra/runs
uv run logmem-analyze --drops --artifacts results/cl-bench-luna results/cl-bench-luna-v2 results/cl-bench-terra/runs
uv run logmem-analyze --charts results/charts --chart-model terra \
    --artifacts results/cl-bench-luna results/cl-bench-luna-v2 results/cl-bench-terra/runs

# A new run (costs money; the spending guard stops at --limit, in USD)
OPENAI_API_KEY=... uv run logmem-run --setup fact-sheet --model luna --runs 1 --limit 1
```

Results live in `results/`: `cl-bench-luna/`, `cl-bench-luna-v2/`, `cl-bench-terra/`, `bird-luna/` and `charts/`. Each has a `MANIFEST.md` that records the code commit behind every run. The whole study cost about $11 in API calls.

## Using logmem as a tool

logmem runs as an MCP server that offers `recall`, `search`, `query` and `describe`. It also has session hooks that load the fact sheet at the start of a session and run the background step at the end. See [`docs/tool.md`](docs/tool.md) for setup with Claude Code.

## Limits

- **Two models from one provider.** The study uses GPT-6 Luna (5 seeds) and GPT-6.1 Terra (3 seeds). The strongest model, Sol, was left out to fit the budget. Terra's findings rest on 3 seeds.
- **One main task.** CL-bench `database_exploration` is the main task, with BIRD as the second benchmark. Results may not carry over to other environments.
- **Our agent, not Hatchery's.** Our Python raw log uses our own prompts and tool names. On Terra it matches Hatchery's exploration (2.24 against 2.33 queries per question), but it scores lower (0.657 against 0.723) and its first steps are shorter. The score gap sits on a few multi-step questions and is about 2 standard errors. It may come from Hatchery's empty system prompt and its stateful API mode. See [`docs/faithfulness-gap.md`](docs/faithfulness-gap.md).
- **v2 reads the live schema itself**, which no other setup does. Those reads are counted and reported as memory-side queries.
- **BIRD runs in exploration mode.** The schema is hidden from the agent, which is our choice and not BIRD's standard setup. Headline BIRD results leave out BIRD's evidence hints.

## Further reading

- [`docs/terra-v2-check.md`](docs/terra-v2-check.md): why v2's apparent win was noise, from comparing the questions before and after the schema change
- [`docs/memory-anchors-old-columns.md`](docs/memory-anchors-old-columns.md): how memory anchors agents to the old schema
- [`docs/logmem-v2-design.md`](docs/logmem-v2-design.md): the v2 design and its decisions
- [`docs/spec.md`](docs/spec.md): the full study specification

## Credits and licences

- Code: MIT.
- [Continual Learning Bench](https://github.com/pgasawa/continual-learning-bench): Apache-2.0, included as a submodule.
- BIRD-derived artifacts in `results/bird-luna/`: CC-BY-SA-4.0.
- Starting point and published baselines: Hatchery, [*The bitter lesson for agent memory*](https://hatchery.build/blog/the-bitter-lesson-for-agent-memory), and its [run logs](https://huggingface.co/datasets/clavia-labs/agent-memory-benchmarks).
