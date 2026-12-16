"""Where logmem keeps its data, and how it survives between processes.

The core `Logmem` keeps Facts and the Index in memory; only the Raw Log is a file. The tool
(MCP server and hooks run as separate processes) needs all of it to persist, so a `Store`
saves the Fact Sheet and the Index inputs next to the Raw Log in `state.json` and rebuilds a
`Logmem` from them. Open per use, close right after: every process then sees the others' writes.

Data directory, first match wins: the `--dir` flag, the `LOGMEM_DIR` environment variable,
then `~/.logmem`. For a per-project memory pass `--dir .logmem` (or set LOGMEM_DIR).
"""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from logmem.core import Logmem
from logmem.facts import Fact, Source
from logmem.rawlog import Turn

ENV_DIR = "LOGMEM_DIR"
STATE_VERSION = 1


def data_dir(explicit: str | Path | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    if os.environ.get(ENV_DIR):
        return Path(os.environ[ENV_DIR]).expanduser()
    return Path.home() / ".logmem"


@dataclass
class State:
    ingested: dict[str, int] = field(default_factory=dict)  # transcript session id -> Raw Log id
    index_inputs: list[dict[str, Any]] = field(default_factory=list)  # to rebuild the Index


class Store:
    def __init__(self, directory: str | Path | None = None) -> None:
        self.directory = data_dir(directory)
        self.state_path = self.directory / "state.json"

    @contextmanager
    def open(self, save: bool = False) -> Iterator[tuple[Logmem, State]]:
        """A `Logmem` loaded from disk. With `save`, the Facts and Index are written back on a
        clean exit (the Raw Log is always written as it goes)."""
        self.directory.mkdir(parents=True, exist_ok=True)
        mem = Logmem(self.directory)
        try:
            state = self._load(mem)
            yield mem, state
            if save:
                self._save(mem, state)
        finally:
            mem.close()

    def _load(self, mem: Logmem) -> State:
        if not self.state_path.exists():
            return State()
        raw = json.loads(self.state_path.read_text())
        sheet = mem.facts.sheet
        for f in raw.get("facts", []):
            src = Source(**f["source"])
            sheet.facts[f["id"]] = Fact(**{**f, "source": src})
        sheet._next_id = raw.get("next_fact_id", len(sheet.facts) + 1)
        state = State(dict(raw.get("ingested", {})), list(raw.get("index_inputs", [])))
        for item in state.index_inputs:
            turns = [
                Turn(role, content, "") for _, role, content in mem.log.turns_of(item["session"])
            ]
            mem.add_index_entry(item["session"], item.get("question"), turns, item.get("proposal"))
        return state

    def _save(self, mem: Logmem, state: State) -> None:
        sheet = mem.facts.sheet
        raw = {
            "version": STATE_VERSION,
            "facts": [asdict(f) for f in sheet.facts.values()],
            "next_fact_id": sheet._next_id,
            "index_inputs": state.index_inputs,
            "ingested": state.ingested,
        }
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(raw, indent=1))
        tmp.replace(self.state_path)
