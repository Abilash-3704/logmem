"""The `logmem` command: `serve` (MCP server over stdio) and `hook session-start|session-end`."""

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="logmem", description="logmem: memory for coding agents (MCP server and hooks)."
    )
    parser.add_argument(
        "--dir", help="data directory (default: $LOGMEM_DIR, else ~/.logmem)", default=None
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="run the MCP server on stdio")
    hook = sub.add_parser("hook", help="run a Claude Code hook (JSON on stdin)")
    hook.add_argument("name", choices=["session-start", "session-end"])
    args = parser.parse_args(argv)
    if args.command == "serve":
        from logmem.server import build_server

        build_server(args.dir).run("stdio")
        return 0
    from logmem.hooks import run_hook

    return run_hook(args.name, args.dir)
