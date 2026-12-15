"""Put the pinned upstream CL-bench harness (a git submodule) on `sys.path`."""

import sys
from pathlib import Path

UPSTREAM_PINNED_COMMIT = "5f8c50eb"
UPSTREAM_DIR = Path(__file__).resolve().parents[2] / "third_party" / "continual-learning-bench"


def ensure_on_path() -> None:
    if not (UPSTREAM_DIR / "src" / "interface.py").exists():
        raise RuntimeError(
            f"upstream CL-bench not found at {UPSTREAM_DIR}; run `git submodule update --init`"
        )
    if str(UPSTREAM_DIR) not in sys.path:
        sys.path.insert(0, str(UPSTREAM_DIR))
