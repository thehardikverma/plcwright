"""Provider registry.

To add a provider, create a small module that builds a :class:`ProviderInfo`
and calls ``register(info)`` (OpenAI-compatible services reuse the shared
adapter, see ``groq.py``), then import it at the bottom of this file."""

from __future__ import annotations

import importlib

from ..errors import ConfigError
from ..types import ProviderInfo
from .base import Adapter

PROVIDERS: dict[str, ProviderInfo] = {}
_ADAPTERS: dict[str, Adapter] = {}


def register(info: ProviderInfo, adapter: Adapter | None = None) -> ProviderInfo:
    """Add a provider. ``adapter`` defaults to the one for ``info.protocol``."""
    PROVIDERS[info.id] = info
    if adapter is not None:
        _ADAPTERS[info.protocol] = adapter
    return info


def adapter_for(info: ProviderInfo) -> Adapter:
    try:
        return _ADAPTERS[info.protocol]
    except KeyError:
        raise ConfigError(f"provider '{info.id}' does not call an LLM") from None


for _name in (
    "offline",
    "openai",
    "anthropic",
    "azure",
    "gemini",
    "groq",
    "xai",
    "mistral",
    "deepseek",
    "openrouter",
    "together",
    "ollama",
    "lmstudio",
    "compatible",
):
    importlib.import_module(f"{__name__}.{_name}")  # each module registers itself

_UI_ORDER = (
    "offline",
    "gemini",
    "groq",
    "openai",
    "anthropic",
    "xai",
    "mistral",
    "deepseek",
    "openrouter",
    "together",
    "azure",
    "ollama",
    "lmstudio",
    "compatible",
)
for _k in sorted(PROVIDERS, key=lambda k: _UI_ORDER.index(k) if k in _UI_ORDER else len(_UI_ORDER)):
    PROVIDERS[_k] = PROVIDERS.pop(_k)

__all__ = ["PROVIDERS", "adapter_for", "register"]
