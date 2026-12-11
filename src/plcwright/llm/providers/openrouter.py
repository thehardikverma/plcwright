from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "openrouter",
        "OpenRouter",
        "openai",
        default_model="openai/gpt-oss-120b",
        default_base_url="https://openrouter.ai/api/v1",
        key_env="OPENROUTER_API_KEY",
        model_env="OPENROUTER_MODEL",
        help="One key for hundreds of models. Models ending in :free cost nothing.",
        signup_url="https://openrouter.ai/keys",
        free_tier="Several ':free' models (rate limited).",
        timeout=180,
        headers=(("X-Title", "PLCwright"), ("HTTP-Referer", "https://github.com/thehardikverma/plcwright")),
        extra_payload=(("usage", {"include": True}),),
        prefer=(r"gpt-oss-120b", r"qwen.*coder", r"deepseek-chat", r"claude.*sonnet"),
    )
)
