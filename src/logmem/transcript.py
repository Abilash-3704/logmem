"""Claude Code transcript (JSONL) to Raw Log turns.

Each line is an event; `user` and `assistant` events carry a message whose content is text or
a list of blocks (text, tool_use, tool_result, thinking). Turns come out as the Raw Log's four
roles: user, assistant, tool_call and tool_result. Unknown or malformed lines are skipped.
"""

import json
from pathlib import Path
from typing import Any

from logmem.rawlog import Turn


def parse_transcript(path: str | Path) -> tuple[list[Turn], str, str]:
    """(turns, started_at, ended_at) of a finished transcript."""
    turns: list[Turn] = []
    for line in Path(path).read_text(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("type") not in ("user", "assistant"):
            continue
        message = event.get("message")
        if not isinstance(message, dict):
            continue
        stamp = str(event.get("timestamp") or "")
        turns.extend(_turns(event["type"], message.get("content"), stamp))
    stamps = [t.timestamp for t in turns if t.timestamp]
    return turns, (stamps[0] if stamps else ""), (stamps[-1] if stamps else "")


def _turns(role: str, content: Any, stamp: str) -> list[Turn]:
    if isinstance(content, str):
        return [Turn(role, content, stamp)] if content.strip() else []
    out: list[Turn] = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text" and str(block.get("text", "")).strip():
            out.append(Turn(role, str(block["text"]), stamp))
        elif kind == "tool_use":
            args = json.dumps(block.get("input", {}), ensure_ascii=False)
            out.append(Turn("tool_call", f"{block.get('name', '?')}: {args}", stamp))
        elif kind == "tool_result":
            out.append(Turn("tool_result", _result_text(block.get("content")), stamp))
    return out


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text", ""))
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""
