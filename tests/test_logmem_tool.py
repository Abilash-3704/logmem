"""logmem as a tool: transcript parsing, Store persistence, Background Step with a stub model,
hooks, and an MCP smoke test over stdio. No real model calls."""

import asyncio
import io
import json
import subprocess
import sys

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from logmem.background import run_background_step
from logmem.hooks import run_hook, session_end, session_start
from logmem.store import Store, data_dir
from logmem.transcript import parse_transcript


class StubLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def complete(self, system, user, tool):
        self.calls.append((system, user, tool))
        return self.reply


def transcript(tmp_path):
    events = [
        {"type": "summary", "summary": "x"},
        {
            "type": "user",
            "timestamp": "2026-01-01T00:00:00Z",
            "message": {"role": "user", "content": "where is the config loaded?"},
        },
        {
            "type": "assistant",
            "timestamp": "2026-01-01T00:00:01Z",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "hmm"},
                    {"type": "text", "text": "Let me grep."},
                    {"type": "tool_use", "name": "Grep", "input": {"pattern": "load_config"}},
                ],
            },
        },
        {
            "type": "user",
            "timestamp": "2026-01-01T00:00:02Z",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "content": [{"type": "text", "text": "settings.py:12: def load_config"}],
                    }
                ],
            },
        },
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in events) + "\nnot json\n")
    return path


REPLY = {
    "facts": [
        {"claim": "load_config lives in settings.py", "first_turn": 3, "last_turn": 4},
        {"claim": "bogus", "first_turn": 99, "last_turn": 99},
    ],
    "index_entry": {"summary": "Found where config is loaded"},
}


def test_parse_transcript(tmp_path):
    turns, started, ended = parse_transcript(transcript(tmp_path))
    assert [t.role for t in turns] == ["user", "assistant", "tool_call", "tool_result"]
    assert turns[2].content.startswith("Grep: ")
    assert turns[3].content == "settings.py:12: def load_config"
    assert (started, ended) == ("2026-01-01T00:00:00Z", "2026-01-01T00:00:02Z")


def test_data_dir_precedence(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGMEM_DIR", str(tmp_path / "env"))
    assert data_dir(tmp_path / "flag") == tmp_path / "flag"
    assert data_dir() == tmp_path / "env"
    monkeypatch.delenv("LOGMEM_DIR")
    assert data_dir().name == ".logmem"


def test_background_step_applies_checked_facts_and_persists(tmp_path):
    store = Store(tmp_path / "mem")
    llm = StubLLM(REPLY)
    turns, s, e = parse_transcript(transcript(tmp_path))
    with store.open(save=True) as (mem, state):
        sid = mem.add_session(None, turns, s, e)
        report = run_background_step(mem, llm, sid, turns)
        state.index_inputs.append(
            {"session": sid, "question": None, "proposal": report["index_entry"]}
        )
        assert len(mem.facts.sheet.facts) == 1  # the bogus one fails the code check
        assert mem.facts.rejections
    assert "Finished Session 1" in llm.calls[0][1]
    with store.open() as (mem, _):  # a fresh process sees it all
        assert "settings.py" in mem.recall("load_config").render()
        assert "Found where config" in mem.recall("").render()
        assert mem.facts.start_session().count("F1") == 1


def test_hooks_end_to_end(tmp_path):
    store = Store(tmp_path / "mem")
    payload = {"session_id": "abc", "transcript_path": str(transcript(tmp_path))}
    msg = session_end(payload, store, StubLLM(REPLY))
    assert "Session 1" in msg and "1 Facts" in msg
    assert "already stored" in session_end(payload, store, StubLLM(REPLY))
    out = json.loads(session_start({}, store))["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    assert "load_config lives in settings.py" in out["additionalContext"]


def test_session_end_without_key_keeps_raw_log(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("logmem.hooks.load_env", lambda *d: None)
    monkeypatch.setattr("logmem.background.load_env", lambda *d: None)
    monkeypatch.setattr(
        "logmem.hooks.OpenAILLM", lambda: (_ for _ in ()).throw(RuntimeError("no key"))
    )
    store = Store(tmp_path / "mem")
    msg = session_end({"session_id": "x", "transcript_path": str(transcript(tmp_path))}, store)
    assert "Background Step skipped" in msg
    with store.open() as (mem, _):
        assert mem.log.session_count() == 1


def test_hook_never_fails_the_host(tmp_path, capsys):
    assert run_hook("session-end", str(tmp_path / "m"), io.StringIO("{not json")) == 0
    assert "failed" in capsys.readouterr().err


def test_entry_points_start(tmp_path):
    for cmd in ([sys.executable, "-m", "logmem", "--help"], ["uv", "run", "logmem", "--help"]):
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        assert out.returncode == 0 and "serve" in out.stdout
    payload = json.dumps({"session_id": "s", "transcript_path": str(transcript(tmp_path))})
    out = subprocess.run(
        [sys.executable, "-m", "logmem", "--dir", str(tmp_path / "m"), "hook", "session-start"],
        input=payload,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0
    assert "Fact Sheet" in json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"]


def test_mcp_smoke_over_stdio(tmp_path):
    store = Store(tmp_path / "mem")
    session_end(
        {"session_id": "abc", "transcript_path": str(transcript(tmp_path))}, store, StubLLM(REPLY)
    )
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "logmem", "--dir", str(tmp_path / "mem"), "serve"]
    )

    async def go():
        async with Client(params) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            result = await client.call_tool("recall", {"query": "load_config"})
            return tools, result.content[0].text

    tools, text = asyncio.run(asyncio.wait_for(go(), 60))
    assert tools == {"recall", "search", "query", "describe"}
    assert "settings.py" in text


def test_background_prompt_and_schema_tell_the_model_to_omit_id_for_new_facts():
    """Real Luna numbered new Facts 1, 2, 3 and every one was rejected as "no Fact 1 to update"."""
    from logmem.background import INSTRUCTIONS, TOOL

    assert "omit id" in INSTRUCTIONS
    id_schema = TOOL["parameters"]["properties"]["facts"]["items"]["properties"]["id"]
    assert "omit for a new one" in id_schema["description"]
