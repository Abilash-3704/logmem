"""The full CL-bench `database_exploration` write-up, regenerated from run artifacts ($0).

One command (`logmem-analyze --report --artifacts runs/study`) prints every table of the study
report: accuracy and score, exploratory queries, first-step time and memory calls before the
first action by block of Questions, silent staleness, Question 103 (the only one a stale price
fails), prc_v2 usage and which
differences exceed the run-to-run spread. All sds are sample sds over the Runs (seeds) of a setup.
"""

import itertools
import re
import statistics as st
from pathlib import Path

from logmem_study.scoregap import QuestionInfo, load_question_infos, question_order
from logmem_study.staleness import (
    PRC_INDISTINGUISHABLE,
    STALE_FAILS_GRADING,
    names_column,
    uses_stale_price,
    uses_stale_usd_price,
    v2_question_ids,
)

BLOCKS = [(1, 10), (11, 20), (21, 30), (31, 40)]
SETUP_ORDER = [
    "no-memory",
    "raw-log",
    "icl",
    "fact-sheet",
    "fact-sheet-750",
    "fact-sheet-3000",
    "logmem",
    "logmem-v2",
]
FACT_SETUPS = ("fact-sheet", "fact-sheet-750", "fact-sheet-3000", "logmem", "logmem-v2")


def _sd(values: list[float]) -> float:
    return st.stdev(values) if len(values) > 1 else 0.0


def _pm(values: list[float], digits: int = 3) -> str:
    return f"{st.mean(values):.{digits}f} ± {_sd(values):.{digits}f}"


def _each(values: list[float], digits: int = 3) -> str:
    return " ".join(f"{v:.{digits}f}" for v in values)


def _group(artifacts: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for artifact in sorted(artifacts, key=lambda a: a["seed"]):
        if artifact.get("benchmark") == "database_exploration":
            groups.setdefault(artifact["memory_setup"], []).append(artifact)
    return {name: groups[name] for name in _ordered(groups)}


def _ordered(groups: dict) -> list[str]:
    known = [s for s in SETUP_ORDER if s in groups]
    return known + sorted(s for s in groups if s not in SETUP_ORDER)


def _block_mean(run: dict, lo: int, hi: int, value) -> float:
    return st.mean(value(q) for q in run["questions"] if lo <= q["number"] <= hi)


def _has_sql(run: dict) -> bool:
    return any("sql" in s for q in run["questions"] for s in q.get("steps", []))


def _accuracy_and_score(groups: dict) -> list[str]:
    lines = ["## Accuracy and score (mean ± sd over seeds; per seed in seed order)", ""]
    lines.append(f"{'setup':<16}{'accuracy':<16}{'per seed':<38}{'score':<16}{'per seed'}")
    for name, runs in groups.items():
        acc, score = [r["accuracy"] for r in runs], [r["score"] for r in runs]
        lines.append(f"{name:<16}{_pm(acc):<16}{_each(acc):<38}{_pm(score):<16}{_each(score)}")
    return lines


def _half(run: dict, lo: int, hi: int) -> tuple[float, float]:
    qs = [q for q in run["questions"] if lo <= q["number"] <= hi]
    return (
        sum(bool(q.get("correct")) for q in qs) / len(qs),
        sum(q.get("reward", 0.0) for q in qs) / len(qs),
    )


def _halves(groups: dict) -> list[str]:
    """Accuracy and score for Q1-20 and Q21-40 per setup and seed, then differences to logmem.

    logmem-v2 behaves like logmem before the schema-change notice, so a gap in Q1-20 between
    them is run-to-run noise; a v2 advantage counts only to the extent it exceeds it in Q21-40."""
    lines = ["## Accuracy and score by half: Q1-20 (before the schema change) and Q21-40", ""]
    lines.append(f"{'setup':<14}{'half':<8}{'accuracy':<16}{'per seed':<20}{'score':<16}per seed")
    halves = {}
    for name, runs in groups.items():
        for lo, hi in ((1, 20), (21, 40)):
            vals = [_half(r, lo, hi) for r in runs]
            halves[(name, lo)] = vals
            acc, score = [a for a, _ in vals], [b for _, b in vals]
            label = f"Q{lo}-{hi}"
            lines.append(
                f"{name:<14}{label:<8}{_pm(acc):<16}{_each(acc, 2):<20}{_pm(score):<16}"
                f"{_each(score, 2)}"
            )
    for ours, other in (("logmem-v2", "logmem"), ("logmem-v2", "fact-sheet")):
        if (ours, 1) not in halves or (other, 1) not in halves:
            continue
        lines += ["", f"{ours} minus {other} (per seed, same seed = same Question order)"]
        for lo, hi in ((1, 20), (21, 40)):
            a, b = halves[(ours, lo)], halves[(other, lo)]
            da = [x[0] - y[0] for x, y in zip(a, b, strict=False)]
            db = [x[1] - y[1] for x, y in zip(a, b, strict=False)]
            lines.append(
                f"  Q{lo}-{hi}: accuracy {st.mean(da):+.3f} ({_each(da, 2)})  "
                f"score {st.mean(db):+.3f} ({_each(db, 2)})"
            )
    return lines


def _v2_flips(groups: dict, orders: dict[int, list[QuestionInfo]]) -> list[str]:
    """Q21-40 Questions where logmem-v2 and logmem disagree, with annotation and prc_v2 use."""
    if "logmem-v2" not in groups or "logmem" not in groups:
        return []
    other = {r["seed"]: r for r in groups["logmem"]}
    lines = ["## Q21-40 Questions where logmem-v2 and logmem disagree (same seed, same order)", ""]
    totals = [0, 0]
    for v2 in groups["logmem-v2"]:
        lm = other.get(v2["seed"])
        if lm is None:
            continue
        annotated = {
            f["fact"]
            for c in v2.get("fact_diagnostics", {}).get("schema_checks", [])
            for f in c["facts"]
            if f["outcome"] == "annotated"
        }
        lines.append(f"seed {v2['seed']}")
        for qv, ql in zip(v2["questions"], lm["questions"], strict=False):
            if qv["number"] < 21 or bool(qv.get("correct")) == bool(ql.get("correct")):
                continue
            wins = bool(qv.get("correct"))
            totals[0 if wins else 1] += 1
            loaded = [f["id"] for f in qv.get("facts_loaded", [])]
            note = sum(1 for i in loaded if i in annotated)

            def uses(q: dict) -> int:
                return sum("prc_v2" in (s.get("sql") or "") for s in q.get("steps", []))

            who = "v2 right, logmem wrong" if wins else "logmem right, v2 wrong"
            lines.append(
                f"  Q{qv['number']} (id {_ids(orders[v2['seed']], qv)}) {who}: "
                f"{note}/{len(loaded)} Facts loaded were annotated at the notice; "
                f"prc_v2 queries v2 {uses(qv)} / logmem {uses(ql)}"
            )
    lines.append(
        f"total: v2 right and logmem wrong {totals[0]}, logmem right and v2 wrong {totals[1]}"
    )
    return lines


def _drop_rows(groups: dict) -> dict[str, dict[str, list[float]]]:
    out = {}
    for name, runs in groups.items():
        before = [_half(r, 1, 20)[0] for r in runs]
        after = [_half(r, 21, 40)[0] for r in runs]
        out[name] = {
            "seeds": [r["seed"] for r in runs],
            "before": before,
            "after": after,
            "drop": [b - a for b, a in zip(before, after, strict=True)],
        }
    return out


def format_drops(artifacts: list[dict]) -> str:
    """Accuracy before (Q1-20) and after (Q21-40) the schema change for every setup, per model.

    raw-log is the difficulty control: it keeps the full history yet its accuracy drops little,
    so a setup's drop beyond raw-log's is attributed to the setup. 'Beyond spread' means the
    two mean drops differ by more than 2 x the larger run-to-run sd of the drops (a rough
    screen, as in the main report, not a test)."""
    by_model: dict[str, list[dict]] = {}
    for a in artifacts:
        if a.get("benchmark") == "database_exploration":
            by_model.setdefault(a.get("model_alias", "?"), []).append(a)
    blocks = []
    for model, items in by_model.items():
        rows = _drop_rows(_group(items))
        lines = [f"## {model}: accuracy before and after the schema change", ""]
        lines.append(
            f"{'setup':<16}{'Q1-20':<16}{'per seed':<26}{'Q21-40':<16}{'per seed':<26}"
            f"{'drop':<16}per seed"
        )
        for name, r in rows.items():
            lines.append(
                f"{name:<16}{_pm(r['before']):<16}{_each(r['before'], 2):<26}"
                f"{_pm(r['after']):<16}{_each(r['after'], 2):<26}"
                f"{_pm(r['drop']):<16}{_each(r['drop'], 2)}"
            )
        control = rows.get("raw-log")
        if control:
            lines += ["", "Drop minus raw-log's drop (raw-log = difficulty control):"]
            for name, r in rows.items():
                if name == "raw-log":
                    continue
                diff = st.mean(r["drop"]) - st.mean(control["drop"])
                bar = 2 * max(_sd(r["drop"]), _sd(control["drop"]))
                verdict = "beyond spread" if abs(diff) > bar else "within spread"
                lines.append(f"  {name:<16}{diff:+.3f}   2 x sd {bar:.3f}   {verdict}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or "No database_exploration artifacts found."


def _exploratory(groups: dict) -> list[str]:
    lines = ["## Exploratory queries per Question (mean ± sd over seeds; per seed)", ""]
    for name, runs in groups.items():
        per = [
            sum(q["exploratory_queries"] for q in r["questions"]) / len(r["questions"])
            for r in runs
        ]
        lines.append(f"{name:<16}{_pm(per, 2):<16}{_each(per, 2)}")
    return lines


def _memory_side(groups: dict) -> list[str]:
    """Memory-side queries (logmem v2's schema reads and replays), where a setup has them."""
    lines = []
    for name, runs in groups.items():
        if not any("memory_side_queries" in q for r in runs for q in r["questions"]):
            continue

        def total(q: dict) -> int:
            side = q.get("memory_side_queries", {})
            return side.get("schema", 0) + side.get("replays", 0)

        side = [st.mean(total(q) for q in r["questions"]) for r in runs]
        both = [st.mean(q["exploratory_queries"] + total(q) for q in r["questions"]) for r in runs]
        lines.append(f"{name:<16}{_pm(side, 2):<16}{_pm(both, 2):<16}{_each(both, 2)}")
    if not lines:
        return []
    head = (
        f"{'setup':<16}{'memory-side':<16}{'exploratory + side':<16}per seed (exploratory + side)"
    )
    return [
        "",
        "## Memory-side queries per Question (schema reads + replays the memory runs itself "
        "against the live database; the agent's exploratory queries are counted apart)",
        "",
        head,
        *lines,
    ]


def _blocks(groups: dict, title: str, value) -> list[str]:
    head = " | ".join(f"Q{lo}-{hi}" for lo, hi in BLOCKS)
    lines = [f"## {title} (mean ± sd over seeds)", "", f"{'setup':<16}{head}"]
    for name, runs in groups.items():
        cells = [_pm([_block_mean(r, lo, hi, value) for r in runs], 1) for lo, hi in BLOCKS]
        lines.append(f"{name:<16}" + " | ".join(cells))
    return lines


def _first_step_memory_calls(q: dict) -> int:
    steps = q.get("steps") or []
    return steps[0].get("memory_calls", 0) if steps else 0


def _ids(order: list[QuestionInfo], q: dict) -> int:
    return order[q["number"] - 1].question_id


def _stale_counts(
    groups: dict, orders: dict[int, list[QuestionInfo]], sensitive: set[int]
) -> dict[str, list[int] | None]:
    """Per setup, stale-price queries per Run (None where the artifacts record no SQL)."""
    counts: dict[str, list[int] | None] = {}
    for name, runs in groups.items():
        if not all(_has_sql(r) for r in runs):
            counts[name] = None
            continue
        counts[name] = [
            sum(
                1
                for q in r["questions"]
                if q["number"] >= 21 and _ids(orders[r["seed"]], q) in sensitive
                for s in q["steps"]
                if s.get("sql") and (uses_stale_price(s["sql"]) or uses_stale_usd_price(s["sql"]))
            )
            for r in runs
        ]
    return counts


def _staleness(
    groups: dict, orders: dict[int, list[QuestionInfo]], sensitive: set[int]
) -> list[str]:
    lines = [
        "## (a) Stale-price queries per Run, relative to no-memory",
        "Queries on items_g2.prc or prc_usd inside the Questions (21-40) where a stale price gives "
        f"another value than prc_v2: {sorted(sensitive)} (the grade differs only on 103).",
        "",
    ]
    counts = _stale_counts(groups, orders, sensitive)
    base = counts.get("no-memory")
    for name, per in counts.items():
        if per is None:
            lines.append(f"{name:<16}not measured (no SQL recorded in these artifacts)")
            continue
        ratio = f"{st.mean(per) / st.mean(base):.2f}" if base and st.mean(base) else "-"
        lines.append(f"{name:<16}{_pm(per, 1):<14}per seed {per}  ratio to no-memory {ratio}")
    lines += [
        "",
        "## (b) Questions (of 20, Q21-40) that started with a Fact naming the stale price column "
        "on the sheet",
        "",
    ]
    for name in FACT_SETUPS:
        runs = groups.get(name)
        if not runs:
            continue
        rows = {"prc": [], "prc_usd": [], "either": []}
        for r in runs:
            qs = [q for q in r["questions"] if q["number"] >= 21]
            for key, test in (
                ("prc", lambda f: names_column(f, "prc")),
                ("prc_usd", lambda f: names_column(f, "prc_usd")),
                ("either", lambda f: names_column(f, "prc") or names_column(f, "prc_usd")),
            ):
                rows[key].append(sum(any(test(f) for f in q.get("facts_loaded", [])) for q in qs))
        lines.append(
            f"{name:<16}prc {rows['prc']}  prc_usd {rows['prc_usd']}  either {rows['either']}"
        )
    return lines


def _grading_accuracy(groups: dict, orders: dict, differing: set[int]) -> list[str]:
    """Question 103 alone (the only one whose grade a stale price changes), against the other
    Questions where a stale price still passes, and the rest of Q21-40."""
    lines = [
        "## Accuracy on Question 103, the only Question a stale price fails "
        "(correct/answered, Q21-40; the evaluator accepts floats within max(tolerance, 1%))",
        "",
        f"{'setup':<16}{'Q103':<28}{'101,105,114,118 (stale passes)':<34}rest of Q21-40",
    ]
    other = differing - STALE_FAILS_GRADING
    for name, runs in groups.items():
        counts = {"g": [0, 0], "o": [0, 0], "r": [0, 0]}
        per = []
        for r in runs:
            order = orders[r["seed"]]
            for q in r["questions"]:
                if q["number"] < 21:
                    continue
                qid = _ids(order, q)
                key = "g" if qid in STALE_FAILS_GRADING else "o" if qid in other else "r"
                counts[key][0] += bool(q["correct"])
                counts[key][1] += 1
                if key == "g":
                    per.append(int(bool(q["correct"])))
        fmt = lambda c: f"{c[0]}/{c[1]} = {c[0] / c[1]:.2f}"  # noqa: E731
        first = f"{fmt(counts['g'])} {per}"
        lines.append(f"{name:<16}{first:<28}{fmt(counts['o']):<34}{fmt(counts['r'])}")
    return lines


def _prc_v2_usage(groups: dict, orders: dict, differing: set[int]) -> list[str]:
    """Do agents look at the new column? Queries naming prc_v2 in the Questions where it matters
    (the five where a stale price gives another value)."""
    lines = [
        "## prc_v2 usage after the Schema Change: queries naming prc_v2 in Questions "
        f"{sorted(differing)} (per Run; Questions with at least one, of {len(differing)})",
        "",
    ]
    pattern = re.compile(r"\bprc_v2\b", re.IGNORECASE)
    for name, runs in groups.items():
        if not all(_has_sql(r) for r in runs):
            lines.append(f"{name:<16}not measured (no SQL recorded in these artifacts)")
            continue
        queries, questions = [], []
        for r in runs:
            order = orders[r["seed"]]
            n = k = 0
            for q in r["questions"]:
                if q["number"] >= 21 and _ids(order, q) in differing:
                    used = sum(bool(pattern.search(s.get("sql") or "")) for s in q["steps"])
                    n, k = n + used, k + bool(used)
            queries.append(n)
            questions.append(k)
        lines.append(
            f"{name:<16}{_pm(queries, 1):<14}per seed {queries}   "
            f"Questions with one {_pm(questions, 1)}"
        )
    return lines


def _costs(groups: dict) -> list[str]:
    lines = ["## Cost per Run, USD (mean ± sd): session | background", ""]
    for name, runs in groups.items():
        sess = [r["cost_usd"]["session"] for r in runs]
        back = [r["cost_usd"]["background"] for r in runs]
        lines.append(f"{name:<16}{_pm(sess, 4)} | {_pm(back, 4)}")
    return lines


def _beyond_spread(groups: dict, series: dict[str, dict[str, list[float]]]) -> list[str]:
    lines = [
        "## Differences larger than 2 x the larger run-to-run sd (a rough screen, not a test)",
        "",
    ]
    for label, data in series.items():
        names = [n for n in groups if n in data]
        hits = []
        for a, b in itertools.combinations(names, 2):
            gap = abs(st.mean(data[a]) - st.mean(data[b]))
            spread = max(_sd(data[a]), _sd(data[b]))
            if gap > 2 * spread:
                hits.append(f"{a} vs {b} ({st.mean(data[a]):.3f} vs {st.mean(data[b]):.3f})")
        lines.append(f"{label}: " + ("; ".join(hits) if hits else "none"))
    return lines


def _quarters(n: int) -> list[tuple[int, int]]:
    """Four blocks of consecutive Questions (BIRD Runs have 51 or 66 Questions, not 40)."""
    edges = [round(n * i / 4) for i in range(5)]
    return [(edges[i] + 1, edges[i + 1]) for i in range(4)]


def _bird_variants(artifacts: list[dict]) -> dict[str, dict[str, list[dict]]]:
    out: dict[str, dict[str, list[dict]]] = {}
    for artifact in sorted(artifacts, key=lambda a: a["seed"]):
        label = artifact.get("benchmark", "")
        if label.startswith("bird_exploration/"):
            out.setdefault(label.split("/", 1)[1], {}).setdefault(
                artifact["memory_setup"], []
            ).append(artifact)
    return out


def format_bird_report(artifacts: list[dict]) -> str:
    """BIRD Mini-Dev Exploration Mode: one section per database and hint variant."""
    variants = _bird_variants(artifacts)
    if not variants:
        return ""
    parts = []
    for label in sorted(variants):
        groups = {n: variants[label][n] for n in _ordered(variants[label])}
        n_questions = len(next(iter(groups.values()))[0]["questions"])
        blocks = _quarters(n_questions)
        head = " | ".join(f"Q{lo}-{hi}" for lo, hi in blocks)
        hint = "WITH the evidence hint" if label.endswith("-hint") else "no hint"
        runs = ", ".join(f"{n}: {len(rs)}" for n, rs in groups.items())
        lines = [f"# BIRD {label} ({hint}), {n_questions} Questions. Runs per setup: {runs}", ""]
        lines.append(f"{'setup':<12}{'accuracy':<16}{'per seed':<20}{'score':<16}per seed")
        for name, rs in groups.items():
            acc, score = [r["accuracy"] for r in rs], [r["score"] for r in rs]
            lines.append(f"{name:<12}{_pm(acc):<16}{_each(acc):<20}{_pm(score):<16}{_each(score)}")
        lines += ["", "Exploratory queries per Question (mean ± sd; per seed)"]
        for name, rs in groups.items():
            per = [sum(q["exploratory_queries"] for q in r["questions"]) / n_questions for r in rs]
            lines.append(f"{name:<12}{_pm(per, 2):<16}{_each(per, 2)}")
        for title, value, digits in (
            ("First-step time, seconds", lambda q: q["first_step_seconds"], 1),
            ("Memory calls before the first action", _first_step_memory_calls, 1),
        ):
            lines += ["", f"{title}, by quarter of the Questions (mean ± sd): {head}"]
            for name, rs in groups.items():
                cells = [
                    _pm([_block_mean(r, lo, hi, value) for r in rs], digits) for lo, hi in blocks
                ]
                lines.append(f"{name:<12}" + " | ".join(cells))
        lines += ["", "Cost per Run, USD (mean ± sd): session | background"]
        for name, rs in groups.items():
            sess = [r["cost_usd"]["session"] for r in rs]
            back = [r["cost_usd"]["background"] for r in rs]
            lines.append(f"{name:<12}{_pm(sess, 4)} | {_pm(back, 4)}")
        series = {
            "accuracy": {n: [r["accuracy"] for r in rs] for n, rs in groups.items()},
            "score": {n: [r["score"] for r in rs] for n, rs in groups.items()},
            "exploratory queries per Question": {
                n: [sum(q["exploratory_queries"] for q in r["questions"]) / n_questions for r in rs]
                for n, rs in groups.items()
            },
        }
        lines += [""] + _beyond_spread(groups, series)
        parts.append("\n".join(lines))
    parts.append(_hint_effect(variants))
    return "\n\n".join(p for p in parts if p)


def _hint_effect(variants: dict[str, dict[str, list[dict]]]) -> str:
    lines = ["# Effect of the evidence hint (accuracy mean ± sd, same setup and database)", ""]
    found = False
    for label in sorted(v for v in variants if v.endswith("-hint")):
        base = label[: -len("-hint")]
        for name, rs in variants[label].items():
            plain = variants.get(base, {}).get(name)
            if not plain:
                continue
            found = True
            a, b = [r["accuracy"] for r in plain], [r["accuracy"] for r in rs]
            gap = st.mean(b) - st.mean(a)
            beyond = abs(gap) > 2 * max(_sd(a), _sd(b))
            lines.append(
                f"{base:<20}{name:<10}no hint {_pm(a)} -> hint {_pm(b)}  gap {gap:+.3f}"
                f"{'  (beyond 2 x sd)' if beyond else ''}"
            )
    return "\n".join(lines) if found else ""


def format_report(artifacts: list[dict], questions_dir: Path) -> str:
    bird = format_bird_report(artifacts)
    groups = _group(artifacts)
    if not groups:
        return bird or "No database_exploration or BIRD artifacts found."
    pre, post = load_question_infos(questions_dir)
    sensitive = v2_question_ids(questions_dir / "questions_post_drift.json") - PRC_INDISTINGUISHABLE
    orders = {r["seed"]: question_order(pre, post, r["seed"]) for rs in groups.values() for r in rs}
    runs_per = ", ".join(f"{n}: {len(rs)}" for n, rs in groups.items())
    series = {
        "accuracy": {n: [r["accuracy"] for r in rs] for n, rs in groups.items()},
        "score": {n: [r["score"] for r in rs] for n, rs in groups.items()},
        "stale-price queries per Run": {
            n: c for n, c in _stale_counts(groups, orders, sensitive).items() if c is not None
        },
        "exploratory queries per Question": {
            n: [
                sum(q["exploratory_queries"] for q in r["questions"]) / len(r["questions"])
                for r in rs
            ]
            for n, rs in groups.items()
        },
    }
    sections = [
        [f"CL-bench database_exploration report. Runs per setup: {runs_per}"],
        _accuracy_and_score(groups),
        _halves(groups),
        _v2_flips(groups, orders),
        _exploratory(groups) + _memory_side(groups),
        _blocks(groups, "First-step time, seconds", lambda q: q["first_step_seconds"]),
        _blocks(groups, "Memory calls before the first action", _first_step_memory_calls),
        _staleness(groups, orders, sensitive),
        _grading_accuracy(groups, orders, sensitive),
        _prc_v2_usage(groups, orders, sensitive),
        _costs(groups),
        _beyond_spread(groups, series),
    ]
    text = "\n\n".join("\n".join(s) for s in sections)
    return f"{text}\n\n{bird}" if bird else text
