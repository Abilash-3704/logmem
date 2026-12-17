"""Model aliases, ids and prices, read from a config file the researcher fills in."""

import json
from dataclasses import dataclass
from pathlib import Path

# Absolute: runners chdir into the upstream repo; setups built there read this default.
DEFAULT_MODELS_PATH = Path(__file__).resolve().parents[2] / "config" / "models.json"
DEFAULT_MODEL = "luna"


class PricingNotConfigured(Exception):
    pass


@dataclass(frozen=True)
class ModelConfig:
    alias: str
    model_id: str
    effort: str
    input_per_mtok: float
    cached_input_per_mtok: float
    output_per_mtok: float

    def cost(self, input_tokens: int, cached_input_tokens: int, output_tokens: int) -> float:
        """USD for one call. Output tokens include reasoning tokens."""
        uncached = input_tokens - cached_input_tokens
        return (
            uncached * self.input_per_mtok
            + cached_input_tokens * self.cached_input_per_mtok
            + output_tokens * self.output_per_mtok
        ) / 1_000_000


def load_model(alias: str, path: Path = DEFAULT_MODELS_PATH) -> ModelConfig:
    """Read one model from the config file; refuse if its prices have not been filled in."""
    entries = json.loads(Path(path).read_text())["models"]
    if alias not in entries:
        raise KeyError(f"model '{alias}' is not in {path} (known: {sorted(entries)})")
    entry = entries[alias]
    prices = {
        k: entry.get(k) for k in ("input_per_mtok", "cached_input_per_mtok", "output_per_mtok")
    }
    missing = [k for k, v in prices.items() if v is None]
    if missing:
        raise PricingNotConfigured(
            f"{path}: model '{alias}' has no {', '.join(missing)}. Fill in the OpenAI prices "
            "(USD per million tokens) before a real run: without them the spending guard "
            "cannot work."
        )
    return ModelConfig(
        alias=alias,
        model_id=entry["model_id"],
        effort=entry.get("effort", "medium"),
        **prices,
    )
