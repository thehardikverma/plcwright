from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "compatible",
        "OpenAI-compatible (custom)",
        "openai",
        default_base_url="",
        needs_key=False,
        key_env="OPENAI_COMPAT_API_KEY",
        base_url_env="OPENAI_COMPAT_BASE_URL",
        model_env="OPENAI_COMPAT_MODEL",
        help="Any server that speaks the OpenAI chat API: vLLM, llama.cpp, LiteLLM, Fireworks, Cerebras, ...",
        free_tier="Depends on the service.",
        timeout=300,
        labels=(("base_url", "Base URL (ends in /v1)"),),
    )
)
