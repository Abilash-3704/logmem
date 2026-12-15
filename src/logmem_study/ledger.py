"""Project-wide spending guard: a persistent cost ledger with a hard limit."""

import json
from pathlib import Path

DEFAULT_LIMIT_USD = 18.0
DEFAULT_LEDGER_PATH = Path(".cache/spend-ledger.json")


class SpendLimitExceeded(Exception):
    """Cumulative spend passed the configured limit; the Run must stop."""


class SpendingGuard:
    """Cumulative spend across Runs, persisted to a JSON file after every call.

    The limit applies to the ledger's whole total, not to one Run, so a Run that starts with
    earlier spend on the ledger has less room. Use a separate ledger file to scope a limit to
    one experiment.
    """

    def __init__(self, path: Path = DEFAULT_LEDGER_PATH, limit_usd: float = DEFAULT_LIMIT_USD):
        self.path = Path(path)
        self.limit_usd = limit_usd

    @property
    def total_usd(self) -> float:
        if not self.path.exists():
            return 0.0
        return float(json.loads(self.path.read_text())["total_usd"])

    def check(self) -> None:
        """Refuse to start another call once the limit has been passed."""
        if self.total_usd > self.limit_usd:
            raise SpendLimitExceeded(self._message(self.total_usd))

    def add(self, cost_usd: float) -> None:
        """Record a call's cost, then stop the Run if the total has passed the limit."""
        total = self.total_usd + cost_usd
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"total_usd": total}))
        tmp.replace(self.path)
        if total > self.limit_usd:
            raise SpendLimitExceeded(self._message(total))

    def _message(self, total: float) -> str:
        return (
            f"spending guard: cumulative spend ${total:.4f} passed the limit "
            f"${self.limit_usd:.2f} (ledger {self.path}); stopping the Run"
        )
