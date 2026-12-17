"""Memory Setups by name, for the batch command.

A Memory Setup is an upstream-registered system named `logmem_<name with - as _>`: the setup
`fact-sheet` is the system `logmem_fact_sheet`. Nothing here imports a setup directly, so a setup
added by another module is in the grid once that module is listed in SETUP_MODULES.
A system class may carry `ALLOWED_MODELS` (a tuple of model aliases) to restrict where it runs.
"""

import importlib

PREFIX = "logmem_"
# Modules that register Memory Setups. All must exist: a missing one is an error, not skipped.
SETUP_MODULES = ("logmem_study.systems", "logmem_study.icl", "logmem_study.logmem_setup")


def system_name(setup: str) -> str:
    return PREFIX + setup.replace("-", "_")


def load_setups() -> dict[str, type]:
    """Import the setup modules (upstream on `sys.path`) and return {setup name: class}."""
    for module in SETUP_MODULES:
        importlib.import_module(module)
    from src.registry import SYSTEMS_REGISTRY

    return {
        name[len(PREFIX) :].replace("_", "-"): cls
        for name, cls in sorted(SYSTEMS_REGISTRY.items())
        if name.startswith(PREFIX)
    }


def allowed_models(cls: type) -> tuple[str, ...] | None:
    return getattr(cls, "ALLOWED_MODELS", None)
