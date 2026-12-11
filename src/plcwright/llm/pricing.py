"""Approximate cost estimates from a price table kept in ``data/pricing.json``.

The numbers are list prices per million tokens and **approximate**: providers
change them often, free tiers are not modelled, and unknown models give no estimate."""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from importlib import resources
from typing import Any

from .types import Usage

DISCLAIMER = "Estimate from approximate list prices (see llm/data/pricing.json). Check your provider's bill."


@lru_cache(maxsize=4)
def _table(path: str = "") -> dict[str, Any]:
    if path:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json.loads(resources.files(__package__).joinpath("data/pricing.json").read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def load_table() -> dict[str, Any]:
    try:
        return _table(os.environ.get("PLCWRIGHT_PRICING_FILE", ""))
    except (OSError, ValueError):
        return {}


def price_for(provider: str, model: str) -> tuple[float, float] | None:
    """(USD per 1M input tokens, USD per 1M output tokens) or None if unknown."""
    table = load_table()
    if provider in table.get("free_providers", []):
        return (0.0, 0.0)
    for row in table.get("models", []):
        if row.get("provider") in (provider, "*") and re.search(str(row.get("match", "$^")), model, re.I):
            return float(row["input"]), float(row["output"])
    return None


def estimate_cost(provider: str, model: str, usage: Usage) -> float | None:
    """Estimated USD for one call, preferring a cost the provider reported itself."""
    if usage.reported_cost is not None:
        return usage.reported_cost
    p = price_for(provider, model)
    if p is None:
        return None
    per = float(load_table().get("per_tokens", 1_000_000))
    return (usage.input_tokens * p[0] + usage.output_tokens * p[1]) / per
