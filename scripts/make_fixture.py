"""Trim one published CL-bench log down to the fields the analysis reads.

Usage: python scripts/make_fixture.py <database_exploration.json.gz> <out.json.gz>

Keeps the original nesting so the fixture parses with the same code as a full log, but drops
everything else (usage, observations, database paths) and keeps each prompt only up to its
Question header.
"""

import gzip
import json
import sys


def header(prompt: str) -> str:
    """Lines up to and including the "Question N/40" header."""
    lines = prompt.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("Question "):
            return "\n".join(lines[: i + 1])
    raise ValueError(prompt[:80])


def trim(log: dict) -> dict:
    runs = []
    for run in log["run_traces"]:
        steps = [
            {
                "step_number": s["step_number"],
                "query": {"prompt": header(s["query"]["prompt"])},
                "response": {"action": s["response"]["action"]},
                "timing": {"response_latency_seconds": s["timing"]["response_latency_seconds"]},
            }
            for s in run["trace"]["interactions"]
        ]
        runs.append({"run_index": run["run_index"], "trace": {"interactions": steps}})
    return {"summary": {"system": log["summary"]["system"]}, "run_traces": runs}


if __name__ == "__main__":
    src, dst = sys.argv[1:3]
    with gzip.open(src) as f:
        out = trim(json.load(f))
    with gzip.open(dst, "wt") as f:
        json.dump(out, f, separators=(",", ":"))
