from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "xai",
        "xAI (Grok)",
        "openai",
        default_model="grok-4",
        default_base_url="https://api.x.ai/v1",
        key_env="XAI_API_KEY",
        model_env="XAI_MODEL",
        help="Grok models from xAI.",
        signup_url="https://console.x.ai",
        free_tier="No standing free tier (promotional credits sometimes).",
        timeout=300,
        token_param="max_completion_tokens",
        prefer=(r"^grok-4$", r"^grok-4(?!.*(?:fast|mini))", r"grok-code", r"^grok-3$"),
    )
)
