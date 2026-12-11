"""Error types raised by the LLM layer.

Every error carries a short ``kind`` (used by the UI and the fallback logic) and
a human-readable message that never contains an API key."""

from __future__ import annotations


class LLMError(Exception):
    """Base class. ``retryable`` errors are worth retrying after a pause."""

    kind = "error"
    retryable = False

    def __init__(self, message: str, *, status: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.failed: list[dict[str, str]] = []  # providers tried before this one (fallback chain)


class ConfigError(LLMError):
    """Missing key / model / URL: fixable by the user before any request."""

    kind = "config"


class AuthError(LLMError):
    kind = "auth"


class QuotaError(LLMError):
    """Out of credit / billing problem. Waiting will not help."""

    kind = "quota"


class RateLimitError(LLMError):
    kind = "rate_limit"
    retryable = True


class ModelNotFoundError(LLMError):
    kind = "model_not_found"


class BadRequestError(LLMError):
    kind = "bad_request"


class ServerError(LLMError):
    kind = "server"
    retryable = True


class NetworkError(LLMError):
    kind = "network"
    retryable = True


class TimeoutFailure(NetworkError):
    kind = "timeout"


class InvalidResponseError(LLMError):
    kind = "invalid_response"
