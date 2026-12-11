"""Adapter interface: one implementation per wire protocol."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from ..types import Completion, ModelInfo, ProviderConfig

TokenCallback = Callable[[str], None]


class Adapter(Protocol):
    def chat(self, cfg: ProviderConfig, messages: list[dict], on_token: TokenCallback | None = None) -> Completion:
        """Send a chat; stream text through ``on_token`` when given."""

    def list_models(self, cfg: ProviderConfig) -> list[ModelInfo]:
        """Return the models the key can use (best effort)."""
