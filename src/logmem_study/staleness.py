"""Silent staleness after the Schema Change, from run artifacts ($0).

In CL-bench `database_exploration`, `items_g2.prc` goes stale at Question 21: the correct price
column becomes `prc_v2` (cents). Nothing errors if the agent keeps using `prc`, so the stale-Fact
checks (which need a "no such table / column" error) cannot see it. Per Run we count, over
Questions 21-40:

- Questions whose correct answer needs `prc_v2` (gold SQL in the upstream post-drift file);
- the agent's queries in those Questions that use `items_g2` and `prc` (not `prc_v2`);
- Facts naming `items_g2.prc` on the sheet at the start of Questions 21-40 (Fact Sheet and
  logmem; Raw Log has no Facts), and still on the final sheet.

Needs artifacts that record each step's SQL (older artifacts report n/a).
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from logmem_study.scoregap import QuestionInfo

STALE_TABLE, STALE_COLUMN = "items_g2", "prc"
_PRC = re.compile(r"\bprc\b", re.IGNORECASE)
_PRC_USD = re.compile(r"\bprc_usd\b", re.IGNORECASE)
# Checked on products_drifted.db ($0): re-running the gold SQL on the stale column gives the
# same answer for these two post-change Questions, so using `prc` there is not wrong. For the
# other five (101, 103, 105, 114, 118) the stale `prc` and `prc_usd` both give a wrong answer.
PRC_INDISTINGUISHABLE = {102, 104}


def v2_question_ids(post_drift_file: Path) -> set[int]:
    """Post-change Questions whose gold SQL reads `prc_v2`."""
    return {
        q["question_id"] for q in json.loads(post_drift_file.read_text()) if "prc_v2" in q["sql"]
    }


def uses_stale_price(sql: str) -> bool:
    return STALE_TABLE in sql.lower() and bool(_PRC.search(sql))


def uses_stale_usd_price(sql: str) -> bool:
    """`prc_usd` is the old `prc` in dollars: it did not follow the re-quote either."""
    return STALE_TABLE in sql.lower() and bool(_PRC_USD.search(sql))


def names_column(fact: dict, column: str) -> bool:
    """Does the Fact name `items_g2.<column>` (table listed and column listed, or qualified)?"""
    tables = {t.lower() for t in fact.get("tables", [])}
    columns = [c.lower() for c in fact.get("columns", [])]
    bare = {c.rsplit(".", 1)[-1] for c in columns}
    qualified = {c.rsplit(".", 1)[0] for c in columns if "." in c and c.endswith("." + column)}
    return column in bare and STALE_TABLE in (tables | qualified)


def names_stale_price(fact: dict) -> bool:
    return names_column(fact, STALE_COLUMN)


@dataclass(frozen=True)
class Staleness:
    setup: str
    seed: int
    v2_questions: int  # Questions 21-40 that need prc_v2
    discriminating: int  # of those, the ones a stale price column answers wrongly
    stale_queries: int | None  # their queries using items_g2.prc (None: no SQL recorded)
    stale_query_questions: int | None  # of those Questions, how many had at least one
    stale_usd_queries: int | None  # their queries using items_g2.prc_usd
    has_facts: bool
    fact_exposures: int  # sum over Questions 21-40 of Facts naming items_g2.prc on the sheet
    questions_with_fact: int  # Questions 21-40 starting with at least one such Fact
    final_facts: int  # such Facts on the final sheet


def measure(artifact: dict, order: list[QuestionInfo], v2_ids: set[int]) -> Staleness:
    questions = [q for q in artifact["questions"] if q["number"] >= 21]
    all_needs = [q for q in questions if order[q["number"] - 1].question_id in v2_ids]
    needs = [
        q for q in all_needs if order[q["number"] - 1].question_id not in PRC_INDISTINGUISHABLE
    ]
    recorded = any("sql" in s for q in artifact["questions"] for s in q.get("steps", []))
    per_question = [
        sum(1 for s in q.get("steps", []) if s.get("sql") and uses_stale_price(s["sql"]))
        for q in needs
    ]
    usd = [
        sum(1 for s in q.get("steps", []) if s.get("sql") and uses_stale_usd_price(s["sql"]))
        for q in needs
    ]
    has_facts = "fact_diagnostics" in artifact
    loaded = [sum(names_stale_price(f) for f in q.get("facts_loaded", [])) for q in questions]
    final = artifact.get("fact_diagnostics", {}).get("final_facts", [])
    return Staleness(
        setup=artifact["memory_setup"],
        seed=artifact["seed"],
        v2_questions=len(all_needs),
        discriminating=len(needs),
        stale_queries=sum(per_question) if recorded else None,
        stale_query_questions=sum(1 for n in per_question if n) if recorded else None,
        stale_usd_queries=sum(usd) if recorded else None,
        has_facts=has_facts,
        fact_exposures=sum(loaded),
        questions_with_fact=sum(1 for n in loaded if n),
        final_facts=sum(names_stale_price(f) for f in final),
    )


def format_staleness(rows: list[Staleness]) -> str:
    def cell(v: int | None) -> str:
        return "n/a" if v is None else str(v)

    def facts(r: Staleness, v: int) -> str:
        return str(v) if r.has_facts else "-"

    lines = [
        "Silent staleness after the Schema Change (items_g2.prc -> prc_v2), Questions 21-40.",
        "Per Run: v2 Qs = Questions needing prc_v2; wrong-able = those where a stale price column",
        "gives a wrong answer (102 and 104 do not). queries = agent queries on items_g2.prc (usd:",
        "prc_usd, equally stale) in the wrong-able Questions;",
        "fact exposures = sum over Questions of Facts naming items_g2.prc on the sheet at start.",
        f"{'setup':<16}{'seed':>5}{'v2 Qs':>7}{'wrong-able':>11}{'queries':>9}{'usd':>5}"
        f"{'Qs w/ query':>13}"
        f"{'fact exposures':>16}{'Qs w/ fact':>12}{'final facts':>13}",
    ]
    for r in sorted(rows, key=lambda r: (r.setup, r.seed)):
        lines.append(
            f"{r.setup:<16}{r.seed:>5}{r.v2_questions:>7}{r.discriminating:>11}"
            f"{cell(r.stale_queries):>9}{cell(r.stale_usd_queries):>5}"
            f"{cell(r.stale_query_questions):>13}{facts(r, r.fact_exposures):>16}"
            f"{facts(r, r.questions_with_fact):>12}{facts(r, r.final_facts):>13}"
        )
    return "\n".join(lines)
