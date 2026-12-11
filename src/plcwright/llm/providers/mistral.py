from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "mistral",
        "Mistral",
        "openai",
        default_model="mistral-large-latest",
        default_base_url="https://api.mistral.ai/v1",
        key_env="MISTRAL_API_KEY",
        model_env="MISTRAL_MODEL",
        help="Mistral and Codestral models.",
        signup_url="https://console.mistral.ai/api-keys",
        free_tier="Free 'Experiment' tier with rate limits (phone verification).",
        prefer=(r"mistral-large-latest", r"codestral-latest", r"mistral-medium-latest", r"mistral-small-latest"),
    )
)
