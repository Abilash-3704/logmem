# Handoff

> **Update 2026-12-20: the experiment phase is over (it ends with Terra); sections below dated 2026-12-17 are partly stale.** See "Current state" right here first.

## Current state (2026-12-20)

- Branch `integration/spec-1`, nothing pushed. 201 tests pass, ruff clean. Latest code commit used by runs: `f377bdc`.
- Results, all committed under `results/`: `cl-bench-luna/` (7 setups x 5 seeds), `bird-luna/` (36 runs), `cl-bench-luna-v2/` (logmem-v2, 5 seeds),
  `cl-bench-terra/` (raw-log, icl, fact-sheet, logmem, logmem-v2 x 3 seeds). Each has `report.txt` and a `MANIFEST.md`.
  One command regenerates a report: `uv run logmem-analyze --report --artifacts <run dirs>`.
- Headlines: ICL is the only setup that clearly beats the others on Luna and on Terra; on Luna the memory setups are indistinguishable from No Memory;
  on Terra raw-log and logmem-v2 are close on accuracy and the memory setups fall sharply after the schema change. logmem-v2's edge over logmem
  appears before the change as well, so it is within noise (`docs/terra-v2-check.md`). Only Question 103 fails with a stale price; all setups fail it on Terra by using the wrong column.
- No Sol runs were made: decision to end with Terra. ICL is enabled for Terra and Sol anyway.
- Spend since the $10 top-up: BIRD $2.257 + v2 $0.492 + Terra $3.857 (includes one lost partial run) = $6.61, under the $7 rule.
  The Terra raw-log runs ($1.308) and the Luna CL-bench batch ($2.156) came earlier. The OpenAI dashboard was not checked for unrecorded usage.
- Tickets: #6 (validation recorded: Luna PASS, Terra gap +0.066), #10, #11, #12, #13 and the spec #1 are open and have been updated; none closed. Pushing is the user's step.
- API keys can carry their own spend limit (a 429 `api_key_spend_limit_exceeded` stops a batch even with credit left).

Written 2026-12-17. State of the repo when this session was cleared. Spec: issue #1 (`docs/spec.md`). Vocabulary: `GLOSSARY.md`. Decisions: `docs/adr/`.

## Where the code is

- Everything is on the local branch `integration/spec-1`. Local `main` was fast-forwarded to `9a6f78a` before this file was added, so `main` is one commit behind `integration/spec-1` (this handoff). Nothing has been pushed.
- `origin` is `git@github-personal:Abilash-3704/logmem.git`. Keep it as is (AGENTS.md).
- Fresh clones need `git submodule update --init` (upstream CL-bench, pinned at `5f8c50eb`, in `third_party/continual-learning-bench`).
- At `9a6f78a`: 158 tests pass, `ruff check` and `ruff format` are clean, no commit has an AI trailer. Tests cost $0 and make no model or network calls.

## Ticket status

All GitHub issues are in `Abilash-3704/logmem`.

| # | Ticket | Status |
|---|--------|--------|
| 1 | Spec: study harness and memory layer | Open. Closes after #12 |
| 2 | Analysis tracer | **Done, closed** |
| 3 | Week-1 gate | **Done, closed** (GO) |
| 4 | Study tracer: No Memory in CL-bench | Merged, **open**. Has run against real models (Luna smoke, Terra) |
| 5 | Raw Log Memory Setup | Merged, **open**. Has run against real models |
| 6 | Raw Log Validation Run | **Not done.** Folded into #12 (see decisions). No dedicated Validation Run command exists |
| 7 | Fact Sheet Memory Setup | Merged, **open**. Never run against a real model |
| 8 | logmem Index and recall | Merged, **open**. Never run against a real model |
| 9 | Stale-fact checks | Merged, **open**. Never run against a real model |
| 10 | Run orchestration and results | Merged, **open**. ICL never run against a real model |
| 11 | BIRD Exploration Mode adapter | Merged, **open**. Never run against a real model |
| 12 | Run the study | **Not done.** Human-run, spends most of the budget |
| 13 | MCP server and Claude Code hooks | Merged, **open**. Real OpenAI path of the tool's Background Step and a live `uvx` install untested |

"Merged" means on `integration/spec-1`, with every acceptance criterion met in code and by $0 tests. Their closing comments were drafted but not posted (the auto-mode check blocked closing issues the user had not asked to close).

## Decisions

Given by the user in the request that asked for this file; recorded as stated.

- **Smoke runs per new setup:** one real Luna smoke run for each setup that has never run for real (Fact Sheet, logmem, ICL, BIRD), with a $1 cap each.
- **#6 folded into #12:** the Raw Log validation against Hatchery's published runs is done as part of the study run, not as a separate ticket or command.
- **Second BIRD database is `formula_1`** (not `thrombosis_prediction`). `SECOND_DATABASE` in `src/logmem_study/bird.py` and `bird/README.md` still say `thrombosis_prediction` and must be changed.
- **Close only $0-verified issues:** close a ticket on GitHub only once what it needs is verified at $0. Tickets whose real-model path is still unverified stay open until their smoke run passes.
- **Drop Sol no-memory:** no Sol run of the No Memory setup.
- **Luna phase before Sol:** finish the Luna phase of the study before any Sol run. Never debug on Sol (spec and budget rules).

Earlier decisions still in force:

- **Terra** runs only with the user's review. After the Week-1 gate, develop and debug the Fact Sheet and logmem setups on Luna only.
- **Background Step** always runs on Luna (ADR 0003).
- **Week-1 spend rule:** the ticket said Sol is cut to Raw Log and logmem only if Week-1 spend exceeds about $3. Week-1 spend was $1.45, so no cut is triggered.

## Spend

Recorded in the per-run ledgers under `.cache/` (gitignored), which are the guard's view. The OpenAI dashboard is the source of truth.

| Ledger | Spent | What |
|---|---|---|
| `.cache/smoke-ledger.json` | $0.1376 | Luna raw-log smoke Run ($0.1013) and Luna no-memory Run (about $0.036) |
| `.cache/terra-ledger.json` | $1.3080 | 3 Terra raw-log Runs (seeds 0-2: $0.49, $0.42, $0.40) |
| **Total recorded** | **about $1.45** | |

- **Budget:** $20 total (OpenAI hard limit about $18 on the account). About $18.5 of budget remains.
- **Possible unrecorded spend:** the #13 agent reported that one test may have made a single real Luna call (cents at most) before it stubbed that test. It is in no ledger. Check the Luna usage on the OpenAI dashboard.
- **Prices:** `config/models.json`, standard short-context tier. Luna $0.10 / $0.01 cached / $0.50 per Mtok in/cached/out, Terra $1 / $0.05 / $5, Sol $2 / $0.10 / $10. Long-context (over 272K input) costs more and is not modelled.
- **Cost scale:** a Luna raw-log Run costs about $0.10, a Terra one about $0.40-0.50. Terra is about 10x Luna, so estimate Sol before running.

## Known gaps

- **Terra faithfulness gap:** our Terra raw-log score is 0.657 (Runs 0.665, 0.702, 0.605) against 0.723 published (Runs 0.697-0.743, sd 0.018). Gap is 0.066 and about 0.056 when paired with the same questions. It concentrates in Questions 11-20 and multi-step aggregate categories. Our First-Step Time block means are also much lower than published (8.7 / 11.6 / 10.5 / 13.0 s against 15.5 / 20.7 / 28.9 / 31.1 s). Details and untested hypotheses (our own prompts and tool names, hidden reasoning state, noise) are in `docs/faithfulness-gap.md`. Prompts were deliberately not changed yet.
- **Memory overhead is real:** memory-call model turns plus tool execution are 65-77% of First-Step Time on Terra (3.3-5.5 memory calls before the first action). Tool execution alone is about 0.01 s.
- **Setups never run against a real model:** Fact Sheet, logmem, ICL, and BIRD. Expect small fixes on each first real run, as with the Raw Log.
- **Real-call paths untested in the standalone tool:** the Background Step in `src/logmem/background.py` (OpenAI Luna), and a live `uvx` install from GitHub.
- **Two Background Step implementations** exist on purpose (`src/logmem/background.py` for the tool, `src/logmem_study/background.py` for the study), so `logmem` never imports study code. They share helpers and the Fact and Index core. ADR 0003 may want more unification.
- **Stale Fact errors:** a real count for Fact Sheet and logmem; a proxy (wrong answer on Questions 21-40 with zero Exploratory Queries) for other setups and old artifacts. The Fact Sheet records, but never acts on, failed or empty queries touching a Fact's names.
- **Background Step is not shown the Index** (deviation from `docs/spec.md`, to keep the Fact Sheet and logmem inputs identical).
- **Fact names must come from the SQL of successful queries.** A Fact whose columns were only seen in result headers or `PRAGMA table_info` is rejected. This hits both setups equally and may reject some real Facts.
- **Suspect matching is by table or column name,** so generic names such as `id` can over-trigger in logmem.
- **Known smell:** `systems.py` and `analysis.py` are the largest modules and may mix concerns.

## Next steps

Run from the repo root. Put `OPENAI_API_KEY=...` in `.env` (gitignored; `.env.example` shows the format). Never print or commit the key.

1. **Push** (user does this): `git push -u origin main` after fast-forwarding `main` to `integration/spec-1` (`git checkout main && git merge --ff-only integration/spec-1`).
2. **Switch the second BIRD database to `formula_1`:** edit `SECOND_DATABASE` in `src/logmem_study/bird.py`, the table and text in `bird/README.md`, and any test that names `thrombosis_prediction`. Obtain the BIRD Mini-Dev databases as described in `bird/README.md`.
3. **Smoke runs on Luna, one per new setup, $1 cap each**, each with its own ledger, one Run, then read the result:
   ```
   uv run logmem-run --setup fact-sheet --model luna --runs 1 --limit 1 --ledger .cache/smoke-fact-sheet.json --out runs/smoke
   uv run logmem-run --setup logmem     --model luna --runs 1 --limit 1 --ledger .cache/smoke-logmem.json     --out runs/smoke
   uv run logmem-run --setup icl        --model luna --runs 1 --limit 1 --ledger .cache/smoke-icl.json        --out runs/smoke
   uv run logmem-run --benchmark bird --database formula_1 --bird-root <unpacked Mini-Dev dir> --setup raw-log --model luna --runs 1 --limit 1 --ledger .cache/smoke-bird.json --out runs/smoke-bird
   uv run logmem-analyze --artifacts runs/smoke
   ```
   Fix what breaks. Check that the Background Step ran (Background cost recorded separately), that Facts reached the next Session's prompt, and that stale-fact records appear for logmem.
4. **Close the verified issues:** for each ticket whose smoke run passed (and #4, #5 now), post a comment and close it as `Abilash-3704` (command prefix in `docs/agents/issue-tracker.md`). Leave #12 and #1 open.
5. **Luna phase of the study (#12, with #6 folded in):**
   ```
   uv run logmem-batch --setups no-memory raw-log icl fact-sheet logmem --models luna --seeds 0 1 2 3 4 --limit <cap> --ledger .cache/study-ledger.json --out runs/study --dry-run
   ```
   Drop `--dry-run` to run. It resumes without re-running finished Runs. Include the Fact Sheet size check (750 / 1,500 / 3,000 tokens) and BIRD on Luna for `european_football_2` and `formula_1`. Compare the Raw Log Luna score with the published Luna `tardigrade_sessions` runs for the validation (#6) using `logmem-analyze --score-gap`.
6. **Sol phase, only after the Luna phase works:** Sol 3 Runs per Memory Setup (seeds 0-2), without the No Memory setup. ICL now also runs on Terra and Sol. Check cumulative spend and review with the user first.
7. **Regenerate results:**
   ```
   uv run logmem-analyze --artifacts runs/study --results
   uv run logmem-analyze --artifacts runs/study --chart docs/headline.png --chart-model luna
   ```
   Commit the Run artifacts (BIRD-derived ones under `bird/` with CC-BY-SA-4.0), record the final spend on #12 (under $20), then close #12 and #1.
8. **Optional:** investigate the faithfulness gap (`docs/faithfulness-gap.md`) before the Sol phase, since fixing prompts changes every later number.

## Update, later on 2026-12-17

- **Smoke runs done** (Luna, shared ledger `.cache/smoke-new-setups.json`, about $0.43 incl. reruns): ICL, Fact Sheet, logmem (CL-bench, 40 Questions) and BIRD `formula_1` (8 Questions, logmem). Bugs found and fixed: Luna sends `"id": 0` for new Facts (all were rejected), and the relative `config/models.json` path broke the Background Step after `chdir`.
- **Artifacts now carry `fact_diagnostics`** (final Facts, rejected proposals, evictions, and for logmem every drop with question, trigger, Fact text and triggering SQL). Smoke artifacts are in `runs/smoke/`, `runs/smoke-diag/` (logmem with diagnostics) and `runs/smoke-bird/`.
- **Open concern, #9:** logmem's suspect rule drops far too many Facts (see the issue comment). Nothing changed in behaviour yet; awaiting review.
- **Open concern, #11:** BIRD's `evidence` hint is included in the prompt and names real columns in 65 of 66 `formula_1` Questions. Awaiting a decision (omit, or report both).
- **`logmem-validate`** (#6) exists; run it on #12's Luna Raw Log Runs.
- **Size check:** setups `fact-sheet-750` and `fact-sheet-3000` (Luna only) exist next to `fact-sheet` (1,500).
- **Closed:** #4, #5, #7, #8. Open: #1, #6, #9, #10, #11, #12, #13.
- BIRD Mini-Dev for the runs: `--bird-root .cache/bird-raw/root` (gitignored).
