# Handoff

Updated 2026-12-20. The experiment phase is finished (it ends with Terra; no Sol runs). Spec: issue #1 (`docs/spec.md`). Vocabulary: `GLOSSARY.md`. Decisions: `docs/adr/`.

## Where things are

- Branch `integration/spec-1`, nothing pushed. `origin` is `git@github-personal:Abilash-3704/logmem.git`; keep it (AGENTS.md). Pushing is the user's step.
- Fresh clones need `git submodule update --init` (upstream CL-bench pinned at `5f8c50eb`, in `third_party/continual-learning-bench`).
- Tests cost $0 and make no model or network calls (`uv run pytest -q`; `uv run ruff check .`). No commit carries an AI trailer.
- API key in `.env` (gitignored; format in `.env.example`). Never print or commit it. The OpenAI key can have its own spend limit, separate from account credit (a 429 `api_key_spend_limit_exceeded` stops a batch).

## Results (all committed; each directory has a `MANIFEST.md` and `report.txt`)

| Directory | Contents |
|---|---|
| `results/cl-bench-luna/` | 7 setups x 5 seeds, CL-bench `database_exploration`, Luna |
| `results/cl-bench-luna-v2/` | logmem-v2, 5 seeds, Luna |
| `results/bird-luna/` | BIRD Mini-Dev, european_football_2 and formula_1, 36 runs (CC-BY-SA-4.0 license file inside) |
| `results/cl-bench-terra/` | raw-log, icl, fact-sheet, logmem, logmem-v2, 3 seeds, Terra |
| `results/charts/` | write-up charts (PNG + CSV) and `drops-before-after.txt` |

Regenerate: `uv run logmem-analyze --report --artifacts <dirs>`, `--drops` (accuracy Q1-20 vs Q21-40, raw-log as control), `--charts <dir> --chart-model terra`, `logmem-validate`.

Findings:
- ICL is the only setup clearly above the others on Luna and on Terra. On Luna the memory setups are indistinguishable from No Memory.
- On Terra, accuracy drops from Q1-20 to Q21-40 by 0.03 (raw-log), 0.10 (icl), 0.33 (fact-sheet), 0.25 (logmem), 0.32 (logmem-v2). Against raw-log as difficulty control, fact-sheet and logmem drop beyond the run-to-run spread; logmem-v2's drop is just inside it. On Luna no drop differs from raw-log's beyond the spread. `results/charts/drops-before-after.txt`.
- logmem-v2 does not measurably improve accuracy; the pre-change gap shows the noise level (`docs/terra-v2-check.md`).
- Only Question 103 fails with a stale price (evaluator tolerance); every setup fails it on Terra by using `prc` or `prc_usd` instead of `prc_v2`.
- BIRD: memory setups are about the same as no memory without the hint; the hint adds +0.18 to +0.26.

## Tickets (`Abilash-3704/logmem`)

Closed: #2, #3, #4, #5, #7, #8, #9. Open: #1 (spec), #6 (validation recorded: Luna PASS, Terra gap +0.066), #10, #11, #12 (spend and results commented), #13 (tool). None has been closed by me beyond that; closing the rest is the user's call.

## Decisions still in force

- Background Step always runs on Luna (ADR 0003). Never debug on Sol. No Sol runs were made.
- Second BIRD database is `formula_1`.
- Budget rule history: $20 total; the last stage capped spend at $7 from the $10 top-up. Spend since the top-up about $6.61 (BIRD $2.257, v2 $0.492, Terra $3.857 incl. one lost partial run). Earlier: Luna CL-bench $2.156, Terra raw-log $1.308. The OpenAI dashboard is the source of truth and has not been checked for unrecorded usage.
- Prices: `config/models.json` (Luna $0.10/$0.01/$0.50, Terra $1/$0.05/$5, Sol $2/$0.10/$10 per Mtok in/cached/out).

## Known gaps

- **Terra faithfulness gap:** our Terra raw-log score 0.657 vs 0.723 published (gap +0.066, outside the 0.036 tolerance, concentrated in Q11-20). Hypotheses in `docs/faithfulness-gap.md`; prompts deliberately not changed.
- **Artifacts do not store final answers**, so Q103-style analysis reads the SQL. Raw-log Terra runs (2026-12-16) predate SQL recording, the 50,000-char result cap and `code_commit`.
- Standalone tool (#13) checked 2026-12-20: real Luna Background Step and `uvx --from <local repo>` install both work after two fixes (see the #13 comment). Not yet tested: install from the GitHub URL (nothing is pushed), and use inside a real Claude Code session. The tool's Fact Sheet header still carries the study's wording ("Facts about the database ... between questions").
- Two Background Step implementations exist on purpose (`src/logmem/background.py` for the tool, `src/logmem_study/background.py` for the study).
- The Background Step is not shown the Index (deviation from `docs/spec.md`). Fact names must come from the SQL of successful queries. Suspect matching is by table or column name.
- `systems.py` and `analysis.py` are the largest modules and may mix concerns.

## Next steps

1. Push (user): fast-forward `main` to `integration/spec-1`, then `git push -u origin main`.
2. Write-up from `results/` and `docs/terra-v2-check.md`; close #6, #10, #11, #12, #1 when satisfied; close #13 once its real-call checks are recorded.
3. Optional: investigate the faithfulness gap before any further study runs.
