"""LLM layer: bring-your-own-key providers, streaming, retries, fallback and cost estimates."""

from .chain import generate, list_models, pick_model, test_connection
from .env import config_from_env, key_from_env, parse_fallbacks
from .errors import (
    AuthError,
    BadRequestError,
    ConfigError,
    InvalidResponseError,
    LLMError,
    ModelNotFoundError,
    NetworkError,
    QuotaError,
    RateLimitError,
    ServerError,
    TimeoutFailure,
)
from .extract import extract_code
from .pricing import DISCLAIMER as PRICING_DISCLAIMER
from .pricing import estimate_cost
from .providers import PROVIDERS
from .types import Completion, ModelInfo, ProviderConfig, ProviderInfo, Usage, redact

__all__ = [
    "PRICING_DISCLAIMER",
    "PROVIDERS",
    "AuthError",
    "BadRequestError",
    "Completion",
    "ConfigError",
    "InvalidResponseError",
    "LLMError",
    "ModelInfo",
    "ModelNotFoundError",
    "NetworkError",
    "ProviderConfig",
    "ProviderInfo",
    "QuotaError",
    "RateLimitError",
    "ServerError",
    "TimeoutFailure",
    "Usage",
    "config_from_env",
    "estimate_cost",
    "extract_code",
    "generate",
    "key_from_env",
    "list_models",
    "parse_fallbacks",
    "pick_model",
    "redact",
    "test_connection",
]
