"""Claude Code hooks: SessionStart loads the Fact Sheet, SessionEnd stores the transcript.

Both read the hook's JSON from stdin. They never fail the host: errors go to stderr and the
exit code stays 0. SessionEnd always keeps the Raw Log; the Background Step runs only if a model
is available (no OPENAI_API_KEY means the Session is stored and Facts are skipped).
"""

import json
import sys
from pathlib import Path
from typing import Any

from logmem.background import LLM, OpenAILLM, load_env, run_background_step
from logmem.store import Store
from logmem.transcript import parse_transcript

TOOLS_HINT = (
    "logmem tools are available: recall(query) searches Facts and earlier Sessions, "
    "search(query) is full-text over the Raw Log, query(sql) is read-only SQL, describe() "
    "shows the layout."
)


def session_start(payload: dict[str, Any], store: Store) -> str:
    """The Claude Code hook output (JSON) that adds the Fact Sheet as context."""
    with store.open(save=True) as (mem, _):
        sheet = mem.start_session()
    context = f"{sheet}\n\n{TOOLS_HINT}"
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}
    )


def session_end(payload: dict[str, Any], store: Store, llm: LLM | None = None) -> str:
    """Store the finished transcript and run the Background Step. Returns a status line."""
    path = payload.get("transcript_path")
    if not path or not Path(path).is_file():
        return "no transcript to store"
    turns, started, ended = parse_transcript(path)
    if not turns:
        return "empty transcript, nothing stored"
    key = str(payload.get("session_id") or path)
    with store.open(save=True) as (mem, state):
        if key in state.ingested:
            return f"session {key} already stored"
        session_id = mem.add_session(None, turns, started, ended)
        state.ingested[key] = session_id
        if llm is None:
            load_env(store.directory, Path(str(payload.get("cwd") or ".")))
            try:
                llm = OpenAILLM()
            except Exception as exc:
                return f"stored as Session {session_id}; Background Step skipped ({exc})"
        try:
            report = run_background_step(mem, llm, session_id, turns)
        except Exception as exc:
            return f"stored as Session {session_id}; Background Step failed ({exc!r})"
        state.index_inputs.append(
            {"session": session_id, "question": None, "proposal": report["index_entry"]}
        )
        return f"stored as Session {session_id}; {len(mem.facts.sheet.facts)} Facts on the sheet"


def run_hook(name: str, directory: str | None, stdin: Any = None, llm: LLM | None = None) -> int:
    try:
        text = (stdin or sys.stdin).read()
        payload = json.loads(text) if text.strip() else {}
        store = Store(directory)
        if name == "session-start":
            print(session_start(payload, store))
        else:
            print(session_end(payload, store, llm), file=sys.stderr)
    except Exception as exc:
        print(f"logmem {name} hook failed: {exc!r}", file=sys.stderr)
    return 0
