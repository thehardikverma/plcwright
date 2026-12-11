"""Plain data types shared by the LLM layer."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .errors import ConfigError


@dataclass(frozen=True)
class ProviderInfo:
    """Static description of a provider. Adding a provider = one of these."""

    id: str
    title: str
    protocol: str  # openai | anthropic | gemini | ollama | azure | offline
    default_model: str = ""
    default_base_url: str = ""
    needs_key: bool = True
    key_env: str = ""
    key_env_alt: tuple[str, ...] = ()
    base_url_env: str = ""
    model_env: str = ""
    help: str = ""
    signup_url: str = ""
    free_tier: str = ""
    timeout: float = 120.0
    local: bool = False
    token_param: str = "max_tokens"  # or max_completion_tokens
    supports_effort: bool = False  # accepts reasoning_effort for any model
    default_max_tokens: int = 0  # 0 = pick automatically from the model name
    prefer: tuple[str, ...] = ()  # regexes, best first, used to auto-pick a model
    headers: tuple[tuple[str, str], ...] = ()
    labels: tuple[tuple[str, str], ...] = ()  # UI label overrides, e.g. (("base_url", "Endpoint"),)
    extra_payload: tuple[tuple[str, Any], ...] = ()

    def label(self, field_name: str, default: str) -> str:
        return dict(self.labels).get(field_name, default)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "protocol": self.protocol,
            "needs_key": self.needs_key,
            "default_model": self.default_model,
            "default_base_url": self.default_base_url,
            "key_env": self.key_env,
            "base_url_env": self.base_url_env,
            "model_env": self.model_env,
            "help": self.help,
            "signup_url": self.signup_url,
            "free_tier": self.free_tier,
            "local": self.local,
            "timeout": self.timeout,
            "labels": dict(self.labels),
            "needs_api_version": self.protocol == "azure",
        }


@dataclass
class ProviderConfig:
    """Everything needed for one provider call. The key is never shown in repr."""

    provider: str = "offline"
    api_key: str = field(default="", repr=False)
    model: str = ""
    base_url: str = ""
    temperature: float | None = 0.2
    max_tokens: int | None = None  # None = sensible default per model
    timeout: float | None = None  # None = provider default
    reasoning_effort: str = ""  # "", minimal/low/medium/high (where supported)
    api_version: str = ""  # Azure OpenAI
    retries: int = 3
    model_is_default: bool = field(default=False, repr=False)

    def __post_init__(self) -> None:
        from .providers import PROVIDERS

        if self.provider not in PROVIDERS:
            raise ConfigError(f"unknown provider '{self.provider}'. Choose: {', '.join(PROVIDERS)}")
        info = PROVIDERS[self.provider]
        self.model = (self.model or "").strip()
        self.model_is_default = not self.model
        if not self.model:
            self.model = info.default_model
        self.base_url = (self.base_url or info.default_base_url).strip().rstrip("/")
        self.api_key = (self.api_key or "").strip()
        self.reasoning_effort = (self.reasoning_effort or "").strip().lower()
        if self.timeout is None:
            self.timeout = info.timeout
        if self.provider == "azure" and not self.api_version:
            self.api_version = "2024-10-21"
        if self.temperature is not None and not 0 <= self.temperature <= 2:
            raise ConfigError("temperature must be between 0 and 2")
        if self.max_tokens is not None and not 16 <= self.max_tokens <= 200_000:
            raise ConfigError("max tokens must be between 16 and 200000")
        if not 1 <= float(self.timeout) <= 1800:
            raise ConfigError("timeout must be between 1 and 1800 seconds")
        self.retries = max(0, min(6, int(self.retries)))

    @property
    def info(self) -> ProviderInfo:
        from .providers import PROVIDERS

        return PROVIDERS[self.provider]

    def public(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "has_key": bool(self.api_key),
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "reasoning_effort": self.reasoning_effort,
        }


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0  # included in output_tokens, shown for information
    reported_cost: float | None = None  # USD, if the provider reported it (OpenRouter)

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.reasoning_tokens += other.reasoning_tokens
        if other.reported_cost is not None:
            self.reported_cost = (self.reported_cost or 0.0) + other.reported_cost

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class Completion:
    text: str
    usage: Usage = field(default_factory=Usage)
    provider: str = ""
    model: str = ""
    finish_reason: str = ""
    latency_ms: int = 0
    retries: int = 0
    failed: list[dict[str, Any]] = field(default_factory=list)  # providers tried before this one


@dataclass(frozen=True)
class ModelInfo:
    id: str
    name: str = ""
    context: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name or self.id, "context": self.context}


_SECRET_PATTERNS = re.compile(
    r"(?i)((?:api[-_]?key|x-goog-api-key|key=|bearer\s+|authorization:\s*)[\"':=\s]*)[A-Za-z0-9_\-.]{8,}"
    r"|\b(?:sk|gsk|xai|pplx|rk|pk)[-_][A-Za-z0-9_\-]{16,}|\bAIza[0-9A-Za-z_\-]{30,}"
)


def redact(text: str, secret: str = "") -> str:
    """Remove the key (and anything that looks like one) from a string."""
    if len(secret) >= 4:  # real keys are long; a 1-char "key" would wreck the message
        text = text.replace(secret, "***")
    return _SECRET_PATTERNS.sub(lambda m: (m.group(1) or "") + "***", text)
