from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "groq",
        "Groq",
        "openai",
        default_model="openai/gpt-oss-120b",
        default_base_url="https://api.groq.com/openai/v1",
        key_env="GROQ_API_KEY",
        model_env="GROQ_MODEL",
        help="Very fast inference of open models. The free tier is rate limited (tokens per minute).",
        signup_url="https://console.groq.com/keys",
        free_tier="Free tier with rate limits (no card needed).",
        token_param="max_completion_tokens",
        supports_effort=True,
        default_max_tokens=4096,
        prefer=(r"gpt-oss-120b", r"qwen.*(?:32b|27b|coder)", r"llama-3\.3-70b", r"kimi", r"gpt-oss-20b"),
    )
)
