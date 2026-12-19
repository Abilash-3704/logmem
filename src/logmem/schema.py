"""Schema snapshots and the re-check of Facts after the database changes ($0, no model call).

Used by logmem v2: when the environment announces a schema change, compare the live schema with
the one seen before (`PRAGMA table_info`), then check every Fact that names an affected table.
A supporting query is re-run only to find a Fact that is certainly false; anything that cannot
be compared with confidence is "unverifiable", never a reason to drop.
Imports nothing from the study code.
"""

import re
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from logmem.facts import result_body

REPLAY_ROWS = 50  # the environment shows at most this many rows
REPLAY_SECONDS = 5.0

Schema = dict[str, dict[str, str]]  # table -> column -> declared type (all lowercase)


def snapshot_counted(path: str | Path) -> tuple[Schema, int]:
    """The schema of a SQLite database, read-only: the table list plus one `PRAGMA table_info`
    per table. Also returns how many statements that took (they are memory-side queries)."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        ]
        schema = {
            name.lower(): {
                row[1].lower(): (row[2] or "").lower()
                for row in conn.execute(f'PRAGMA table_info("{name}")').fetchall()
            }
            for name in names
        }
        return schema, 1 + len(names)
    finally:
        conn.close()


def snapshot(path: str | Path) -> Schema:
    return snapshot_counted(path)[0]


@dataclass
class SchemaDiff:
    removed_tables: list[str] = field(default_factory=list)
    added_tables: list[str] = field(default_factory=list)
    removed_columns: dict[str, list[str]] = field(default_factory=dict)
    added_columns: dict[str, list[str]] = field(default_factory=dict)
    retyped_columns: dict[str, list[str]] = field(default_factory=dict)

    @property
    def affected_tables(self) -> set[str]:
        """Tables whose shape changed (or that went away): Facts naming them need a re-check."""
        return (
            set(self.removed_tables)
            | set(self.removed_columns)
            | set(self.added_columns)
            | set(self.retyped_columns)
        )

    @property
    def empty(self) -> bool:
        return not (self.affected_tables or self.added_tables)

    def to_dict(self) -> dict:
        return {
            "removed_tables": self.removed_tables,
            "added_tables": self.added_tables,
            "removed_columns": self.removed_columns,
            "added_columns": self.added_columns,
            "retyped_columns": self.retyped_columns,
        }


def diff(old: Schema, new: Schema) -> SchemaDiff:
    out = SchemaDiff(
        removed_tables=sorted(set(old) - set(new)), added_tables=sorted(set(new) - set(old))
    )
    for table in sorted(set(old) & set(new)):
        before, after = old[table], new[table]
        if gone := sorted(set(before) - set(after)):
            out.removed_columns[table] = gone
        if added := sorted(set(after) - set(before)):
            out.added_columns[table] = added
        if retyped := sorted(c for c in set(before) & set(after) if before[c] != after[c]):
            out.retyped_columns[table] = retyped
    return out


# ---- re-running a supporting query -----------------------------------------------------------


@dataclass
class Replay:
    """`status`: ok | missing (a table or column is gone) | timeout | error (anything else).
    Only `missing` shows that the Fact is no longer true; the rest are unverifiable."""

    status: str
    rows: list[list[str]] = field(default_factory=list)
    detail: str = ""


_MISSING_OBJECT = re.compile(r"no such (table|column)", re.IGNORECASE)


def replay(sql: str, path: str | Path) -> Replay:
    """Re-run one recorded SELECT on the live database: read-only, REPLAY_SECONDS, one row more
    than the environment would show (so a longer result is noticed)."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    deadline = time.monotonic() + REPLAY_SECONDS
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
    try:
        rows = conn.execute(sql.strip().rstrip(";")).fetchmany(REPLAY_ROWS + 1)
    except sqlite3.Error as exc:
        message = str(exc)
        if "interrupted" in message.lower():
            return Replay("timeout", detail=message)
        status = "missing" if _MISSING_OBJECT.search(message) else "error"
        return Replay(status, detail=message)
    finally:
        conn.close()
    return Replay("ok", [[clean(v) for v in row] for row in rows])


def clean(value: object) -> str:
    """A cell as the environment displays it: NULL, newlines and tabs collapsed to spaces."""
    text = "NULL" if value is None else str(value)
    return re.sub(r"[\r\n\t]+", " ", text)


_INTROSPECTION = re.compile(
    r"\bsqlite_(master|schema|temp_master)\b|\bpragma\b|\bpragma_\w+|^\s*\.(schema|tables)\b",
    re.IGNORECASE,
)


def is_introspection(sql: str) -> bool:
    """A query about the schema itself (sqlite_master, PRAGMA, .schema, .tables). Its result
    changes whenever the schema does, so it says nothing about whether a Fact still holds."""
    return bool(_INTROSPECTION.search(sql))


def limit_without_order(sql: str) -> bool:
    """A LIMIT with no ORDER BY picks rows in no fixed order: its result cannot be compared."""
    has_limit = re.search(r"\blimit\b", sql, re.IGNORECASE)
    return bool(has_limit) and not re.search(r"\border\s+by\b", sql, re.IGNORECASE)


# ---- reading the environment's result table --------------------------------------------------


@dataclass
class Parsed:
    rows: list[list[str]] | None = None
    problem: str = ""  # why the result cannot be compared; empty when `rows` is usable


def parse_table(text: str) -> Parsed:
    """The data rows of the environment's padded result table (header, `---+---` rule, rows).
    Cells are cut at the column widths the rule gives, so a `|` inside a value is not a problem.
    Anything that is not a clean, complete table says why in `problem`."""
    lines = [ln for ln in result_body(text).splitlines() if ln.strip()]
    if len(lines) < 2 or set(lines[1]) - set("-+ "):
        return Parsed(problem="not a result table")
    if any(ln.startswith("... (showing") or "[truncated:" in ln for ln in lines):
        return Parsed(problem="the displayed result was truncated")
    widths = [len(part) for part in lines[1].split("-+-")]
    total = sum(widths) + 3 * (len(widths) - 1)
    rows = []
    for ln in lines[2:]:
        if len(ln.rstrip()) > total:
            return Parsed(problem="a row does not fit the column widths")
        ln = ln.ljust(total)
        cells, pos = [], 0
        for i, width in enumerate(widths):
            cells.append(ln[pos : pos + width].strip())
            pos += width
            if i < len(widths) - 1:
                if ln[pos : pos + 3] != " | ":
                    return Parsed(problem="a row does not fit the column widths")
                pos += 3
        rows.append(cells)
    return Parsed(rows)


def _key(cell: str) -> tuple:
    text = re.sub(r"\s+", " ", cell).strip()
    if text == "NULL":
        return ("null",)
    try:
        number = float(text)
    except ValueError:
        return ("text", text)
    return ("num", float(f"{number:.6g}")) if number == number else ("text", text)


def same_rows(replayed: list[list[str]], original: list[list[str]]) -> bool:
    """The same rows as a multiset (order ignored); numbers compare to 6 significant digits,
    whitespace is collapsed, NULL equals NULL."""
    count = lambda rows: Counter(tuple(_key(c) for c in row) for row in rows)  # noqa: E731
    return count(replayed) == count(original)
