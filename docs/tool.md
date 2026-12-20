# logmem as a tool (MCP server and Claude Code hooks)

logmem gives a coding agent memory across Sessions. It stores every finished Session verbatim (the
Raw Log), keeps a short Fact Sheet of checked Facts, and an Index of pointers into the Raw Log.
The agent reaches it through four MCP tools: `recall`, `search`, `query` (read-only SQL over the Raw
Log) and `describe`. Claude Code hooks add and load memory automatically. Source: `src/logmem/`
(core plus `server.py`, `hooks.py`, `cli.py`); none of it imports the study code.

## Install and run

One command, no checkout needed (`uvx` fetches and caches it):

    uvx --from git+https://github.com/Abilash-3704/logmem logmem serve

From a checkout: `uv run logmem serve`, or `python -m logmem serve`. The package installs one
console script, `logmem`, with `serve` and `hook session-start|session-end`. (It shares a package
with the study, so the first `uvx` run downloads the study's dependencies too.) Python 3.13 or 3.14 is
required (`requires-python` stops below 3.15, where `litellm`'s `fastuuid` has no wheel and `uvx` fails
to build it). When installing from a local path, uv reuses its cached build until `pyproject.toml`
changes; run `touch pyproject.toml` after editing the source.

## Data directory

Chosen in this order: `--dir PATH` (before the subcommand), the `LOGMEM_DIR` environment variable,
else `~/.logmem`. It holds `raw.db` (the Raw Log, SQLite) and `state.json` (Facts, Index inputs,
which transcripts are stored). For a per-project memory use `--dir .logmem` or `LOGMEM_DIR`, and
add it to `.gitignore`. The server and hooks must use the same directory.

## The Background Step and the model

On SessionEnd, one model call reads the finished Session and the Fact Sheet and proposes Facts and
the Session's Index entry; the core checks each Fact against the Raw Log before keeping it. The
default model is OpenAI Luna (`LOGMEM_MODEL` overrides the id), with `OPENAI_API_KEY` from the
environment, `<data dir>/.env` or `./.env`. Without a key the Session is still stored in the Raw
Log (so `search`, `query` and `recall` over it work) and only the Facts and Index entry are skipped.
In code the model is any object with `complete(system, user, tool)` (`logmem.background.LLM`).

## Claude Code

Add the MCP server and both hooks to `.claude/settings.json` (project) or `~/.claude/settings.json`
(all projects), and the server to `.mcp.json`:

`.mcp.json`

    {"mcpServers": {"logmem": {"command": "uvx",
      "args": ["--from", "git+https://github.com/Abilash-3704/logmem", "logmem", "serve"]}}}

`.claude/settings.json`

    {"hooks": {
      "SessionStart": [{"hooks": [{"type": "command",
        "command": "uvx --from git+https://github.com/Abilash-3704/logmem logmem hook session-start"}]}],
      "SessionEnd": [{"hooks": [{"type": "command",
        "command": "uvx --from git+https://github.com/Abilash-3704/logmem logmem hook session-end"}]}]
    }}

SessionStart loads the Fact Sheet as additional context. SessionEnd reads the transcript JSONL
named in the hook's stdin (`transcript_path`), stores it, and runs the Background Step; it never
fails the session (errors go to stderr) and a transcript is stored once.

Demo: work in a project for a session and exit; start a new session (the Fact Sheet appears in
context) and ask "what did we find about X last time?". The agent can `recall` it, `search` the
old transcript, or `describe` the Raw Log.

## Cursor

Cursor supports the tools only; there is no automatic loading or saving. Add to `.cursor/mcp.json`
(or `~/.cursor/mcp.json`) the same `logmem` entry as in `.mcp.json` above. The memory is read, not
written: fill it from Claude Code Sessions, or by running the hook by hand on a transcript:

    echo '{"session_id":"s1","transcript_path":"/path/to/t.jsonl"}' | uvx --from ... logmem hook session-end

Ask Cursor's agent to call `recall` first in its rules.
