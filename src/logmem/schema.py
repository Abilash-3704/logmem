"""Schema snapshots and the re-check of Facts after the database changes ($0, no model call).

Used by logmem v2: when the environment announces a schema change, compare the live schema with
the one seen before (`PRAGMA table_info`), then check every Fact that names an affected table.
Imports nothing from the study code.
"""

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from logmem.facts import result_body

REPLAY_ROWS = 50
REPLAY_SECONDS = 5.0

Schema = dict[str, dict[str, str]]  # table -> column -> declared type (all lowercase)


def snapshot(path: str | Path) -> Schema:
    """The schema of a SQLite database, read-only (`PRAGMA table_info` for every table)."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        ]
        return {
            name.lower(): {
                row[1].lower(): (row[2] or "").lower()
                for row in conn.execute(f'PRAGMA table_info("{name}")').fetchall()
            }
            for name in names
        }
    finally:
        conn.close()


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


def replay(sql: str, path: str | Path) -> list[list[str]] | None:
    """Re-run one recorded SELECT on the live database, read-only with a time and row limit.
    Returns the rows as cleaned text cells (None when the query fails: missing object, timeout)."""
    import time

    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    deadline = time.monotonic() + REPLAY_SECONDS
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
    try:
        rows = conn.execute(sql.strip().rstrip(";")).fetchmany(REPLAY_ROWS)
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return [[_clean(v) for v in row] for row in rows]


def _clean(value: object) -> str:
    text = "NULL" if value is None else str(value)
    return re.sub(r"[\r\n\t]+", " ", text).strip()


def parse_table(text: str) -> list[list[str]] | None:
    """Data rows of the environment's padded result table (header, `---+---` rule, rows), or None
    when `text` is not such a table (an error, "(no results)", a meta-command's output)."""
    lines = [
        ln
        for ln in result_body(text).splitlines()
        if ln.strip() and not ln.startswith("... (showing")
    ]
    if len(lines) < 2 or set(lines[1]) - set("-+ "):
        return None
    return [[c.strip() for c in ln.split(" | ")] for ln in lines[2:]]


def same_rows(replayed: list[list[str]], original: list[list[str]]) -> bool:
    """Equal result, row by row (both cut at the row limit: the environment shows 50 rows too)."""
    return replayed[:REPLAY_ROWS] == original[:REPLAY_ROWS]
