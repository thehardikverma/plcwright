"""Rule-based safety linter for generated PLC programs."""

from .linter import RULES, Finding, lint

__all__ = ["RULES", "Finding", "lint"]
