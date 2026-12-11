"""OpenAI (native). Reasoning models (o-series, GPT-5 class) are handled in the shared adapter."""

from __future__ import annotations

from ..types import ProviderInfo
from . import register
from .openai_protocol import OpenAIAdapter

register(
    ProviderInfo(
        "openai",
        "OpenAI",
        "openai",
        default_model="gpt-5-mini",
        default_base_url="https://api.openai.com/v1",
        key_env="OPENAI_API_KEY",
        base_url_env="OPENAI_BASE_URL",
        model_env="OPENAI_MODEL",
        help="GPT-4.1, GPT-5 and o-series reasoning models.",
        signup_url="https://platform.openai.com/api-keys",
        free_tier="No free API tier (pay as you go, small prepaid credit).",
        timeout=300,
        token_param="max_completion_tokens",
        prefer=(r"^gpt-5(?:\.\d+)?-mini$", r"^gpt-5(?:\.\d+)?$", r"^gpt-4\.1-mini", r"^gpt-4\.1$", r"^gpt-4o"),
    ),
    OpenAIAdapter(),
)
