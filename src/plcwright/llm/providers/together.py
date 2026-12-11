from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "together",
        "Together AI",
        "openai",
        default_model="openai/gpt-oss-120b",
        default_base_url="https://api.together.xyz/v1",
        key_env="TOGETHER_API_KEY",
        model_env="TOGETHER_MODEL",
        help="Open models (Llama, Qwen, DeepSeek, GPT-OSS) on Together's cloud.",
        signup_url="https://api.together.ai/settings/api-keys",
        free_tier="Some free models / trial credit; check current terms.",
        prefer=(r"gpt-oss-120b", r"Qwen.*Coder", r"Llama-3\.3-70B", r"DeepSeek-V3"),
    )
)
