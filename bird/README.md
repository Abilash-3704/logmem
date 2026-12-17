# BIRD Mini-Dev in Exploration Mode

Everything in this folder is derived from BIRD (https://bird-bench.github.io/, Li et al., 2023)
and is licensed CC-BY-SA-4.0 (`LICENSE-CC-BY-SA-4.0.txt`). The adapter code in
`src/logmem_study/bird.py` is the repository's own code (MIT) and contains no BIRD data. The
BIRD databases and questions are never committed; fetch them as below.

Results on this Benchmark are labelled **BIRD Mini-Dev (Exploration Mode)**. Exploration Mode is
not BIRD's standard setup: the schema is hidden, the agent explores with Exploratory Queries,
and its final ANSWER is one SQL statement graded by execution match (result set equals the gold
SQL's result set; order and duplicates ignored). Feedback says only correct or incorrect: the
gold SQL and its result are never shown, because they would reveal the schema.

## Obtaining the official Mini-Dev SQLite databases

1. Questions: `data/mini_dev_sqlite.jsonl` from https://huggingface.co/datasets/birdsql/bird_mini_dev
   (the canonical version; fields `question_id`, `db_id`, `question`, `evidence`, `SQL`, `difficulty`).
2. Databases: the Mini-Dev package linked from https://github.com/bird-bench/mini_dev
   (https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip, or the HuggingFace dataset above).
   Unzip it so that `<root>/dev_databases/<db_id>/<db_id>.sqlite` exists, e.g.
   `<root>/dev_databases/european_football_2/european_football_2.sqlite`.
   The SQLite databases are the original BIRD dev databases.
3. Use them:

       from logmem_study.bird import BirdExploration, database_path
       task = BirdExploration(db_path=str(database_path(root, "european_football_2")),
                              questions_path="mini_dev_sqlite.jsonl", db_id="european_football_2")

   `BirdExploration` is a CL-bench `ContinualLearningTask` (same `DatabaseAction` QUERY/ANSWER
   schema, "Question N/total" headers, regret-based reward as `database_exploration`).
   `setup()` does not download anything. The database is opened read-only.
   For BIRD the base system prompt (`memory.BIRD_BASE_PROMPT`) and the `answer` tool say the ANSWER
   is one SQL statement; every Memory Setup gets that same prompt apart from its memory section.
4. Run it (Luna only, not the `icl` setup):

       uv run logmem-run --benchmark bird --database european_football_2 --bird-root <root> --setup raw-log
       uv run logmem-batch --benchmark bird --database formula_1 --bird-root <root>

   BIRD's `evidence` hint is **left out by default**: it names real columns in nearly every
   Question (65 of 66 in formula_1), so with it Exploration Mode is not schema-blind. Pass
   `--bird-evidence` for the with-hint variant; its artifacts are labelled
   `bird_exploration/<db>-hint` and named `bird_<db>-hint_...`. Headline: no hint, four Memory
   Setups x 3 seeds per database; secondary: with hint, raw-log and logmem x 3 seeds.

   Questions run in file order (no shuffle: BIRD has no Schema Change). Artifacts are named
   `bird_<db>_<setup>_<model>_seed<n>.json` with `benchmark: "bird_exploration/<db>"`.

## Databases

The first database is `european_football_2`. The second is the Mini-Dev database with the most
Questions other than `european_football_2`, from `data/mini_dev_sqlite.jsonl` as of 2026-12-16
(the 2026 update of Mini-Dev, still 500 Questions in 11 databases):

| database | Questions |
|---|---|
| thrombosis_prediction | 86 |
| card_games | 69 |
| formula_1 | 55 |
| superhero | 50 |
| california_schools | 49 |
| financial | 46 |
| student_club | 37 |
| toxicology | 32 |
| codebase_community | 31 |
| european_football_2 | 31 |
| debit_card_specializing | 14 |

**Second database: `formula_1`** (`SECOND_DATABASE` in `bird.py`), chosen by the study owner. It is not the
largest other database in the 2026 Mini-Dev (`thrombosis_prediction`, 86 Questions, is), but it is the
largest in the earlier release.

Caveats: `european_football_2` is not the largest database in either version of Mini-Dev, so
"most Questions after european_football_2" is read as "largest other than european_football_2".
Before the 2026 update (archive `bird_mini_dev_2025-07-04`, and the GitHub README) the counts were
formula_1 66, superhero 52, card_games 52, european_football_2 51, thrombosis_prediction 50, ...,
so the answer would be `formula_1`. If the study should follow the older release, change
`SECOND_DATABASE`. To recheck: count `db_id` in `data/mini_dev_sqlite.jsonl`.
