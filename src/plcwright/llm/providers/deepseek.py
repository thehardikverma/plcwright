from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "deepseek",
        "DeepSeek",
        "openai",
        default_model="deepseek-chat",
        default_base_url="https://api.deepseek.com/v1",
        key_env="DEEPSEEK_API_KEY",
        model_env="DEEPSEEK_MODEL",
        help="DeepSeek chat and reasoner models (very low price).",
        signup_url="https://platform.deepseek.com/api_keys",
        free_tier="No free tier; very cheap pay as you go.",
        timeout=300,
        prefer=(r"^deepseek-chat$", r"^deepseek-reasoner$"),
    )
)
