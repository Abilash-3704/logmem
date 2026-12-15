"""Fetch (or read cached) published CL-bench logs from HuggingFace."""

import shutil
import tarfile
import urllib.request
from pathlib import Path

ARCHIVE_URL = (
    "https://huggingface.co/datasets/clavia-labs/agent-memory-benchmarks/resolve/main/"
    "cl-bench.tar.gz"
)

# Memory Setup -> the system name in Hatchery's run directories.
SYSTEMS = {"raw-log": "tardigrade_sessions", "icl": "icl"}
# Model -> the name in Hatchery's run directories.
MODELS = {"luna": "gpt-6-luna", "terra": "gpt-6.1-terra", "sol": "gpt-6.1-sol"}


def cached_path(cache_dir: Path, model: str, setup: str) -> Path:
    return cache_dir / f"{setup}_{model}.json.gz"


def fetch_log(cache_dir: Path, model: str, setup: str) -> Path:
    """Return the cached `database_exploration` log, downloading the archive on first use."""
    target = cached_path(cache_dir, model, setup)
    if target.exists():
        return target
    wanted = f"/{SYSTEMS[setup]}_{MODELS[model]}_"
    cache_dir.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(ARCHIVE_URL) as response:  # noqa: S310 (fixed https URL)
        with tarfile.open(fileobj=response, mode="r|gz") as archive:
            for member in archive:
                if wanted in member.name and member.name.endswith("/database_exploration.json.gz"):
                    source = archive.extractfile(member)
                    assert source is not None
                    with target.open("wb") as out:
                        shutil.copyfileobj(source, out)
                    return target
    raise FileNotFoundError(f"no {setup} log for {model} in the published archive")
