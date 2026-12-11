from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "lmstudio",
        "LM Studio (local)",
        "openai",
        default_base_url="http://localhost:1234/v1",
        needs_key=False,
        key_env="LMSTUDIO_API_KEY",
        base_url_env="LMSTUDIO_BASE_URL",
        model_env="LMSTUDIO_MODEL",
        help="Start the local server in LM Studio (Developer tab) and load a model. Runs on your computer.",
        signup_url="https://lmstudio.ai",
        free_tier="Free, runs locally.",
        timeout=600,
        local=True,
        prefer=(r"coder", r"qwen", r"llama"),
    )
)
