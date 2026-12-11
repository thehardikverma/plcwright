"""Anthropic Claude via the native Messages API (system prompt, x-api-key, SSE streaming)."""

from __future__ import annotations

import time
from typing import Any

from .. import http
from ..errors import BadRequestError, ConfigError, InvalidResponseError, LLMError
from ..types import Completion, ModelInfo, ProviderConfig, ProviderInfo, Usage, redact
from . import register
from .base import TokenCallback

INFO = ProviderInfo(
    "anthropic",
    "Anthropic Claude",
    "anthropic",
    default_model="claude-sonnet-4-5",
    default_base_url="https://api.anthropic.com/v1",
    key_env="ANTHROPIC_API_KEY",
    base_url_env="ANTHROPIC_BASE_URL",
    model_env="ANTHROPIC_MODEL",
    help="Claude models through the native Messages API.",
    signup_url="https://console.anthropic.com/settings/keys",
    free_tier="No free API tier (pay as you go, small prepaid credit).",
    timeout=300,
    prefer=(r"claude-sonnet-4-5", r"claude-sonnet", r"claude-opus", r"claude-haiku"),
)
API_VERSION = "2023-06-01"


def _headers(cfg: ProviderConfig) -> dict[str, str]:
    return {"x-api-key": cfg.api_key, "anthropic-version": API_VERSION}


def _split(messages: list[dict]) -> tuple[str, list[dict[str, Any]]]:
    """Claude takes the system prompt separately and wants alternating user/assistant turns."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns: list[dict[str, Any]] = []
    for m in messages:
        if m["role"] == "system":
            continue
        role = "assistant" if m["role"] == "assistant" else "user"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += "\n\n" + m["content"]
        else:
            turns.append({"role": role, "content": m["content"]})
    return system, turns


class AnthropicAdapter:
    def chat(self, cfg: ProviderConfig, messages: list[dict], on_token: TokenCallback | None = None) -> Completion:
        if not cfg.api_key:
            raise ConfigError(f"Anthropic needs an API key. Get one at {INFO.signup_url}")
        if not cfg.model:
            raise ConfigError("Anthropic: choose a model")
        system, turns = _split(messages)
        payload: dict[str, Any] = {"model": cfg.model, "max_tokens": cfg.max_tokens or 8192, "messages": turns}
        if system:
            payload["system"] = system
        if cfg.temperature is not None:
            payload["temperature"] = cfg.temperature
        stream = on_token is not None
        if stream:
            payload["stream"] = True
        t0 = time.monotonic()
        for _ in range(3):
            try:
                return self._stream(cfg, payload, on_token, t0) if stream else self._once(cfg, payload, t0)
            except BadRequestError as e:
                if "temperature" in str(e).lower() and "temperature" in payload:
                    del payload["temperature"]  # newer models fix the temperature themselves
                    continue
                raise
        raise BadRequestError("Anthropic rejected the request parameters")

    def _once(self, cfg: ProviderConfig, payload: dict[str, Any], t0: float) -> Completion:
        data = http.request_json(
            f"{cfg.base_url}/messages",
            headers=_headers(cfg),
            payload=payload,
            timeout=float(cfg.timeout or 300),
            label=INFO.title,
            secret=cfg.api_key,
        )
        try:
            text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError, AttributeError):
            raise InvalidResponseError(f"Anthropic: unexpected response: {str(data)[:200]}") from None
        u = data.get("usage") or {}
        usage = Usage(int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0))
        return self._done(cfg, text, str(data.get("stop_reason") or ""), usage, t0)

    def _stream(
        self, cfg: ProviderConfig, payload: dict[str, Any], on_token: TokenCallback | None, t0: float
    ) -> Completion:
        parts: list[str] = []
        usage, finish = Usage(), ""
        lines = http.stream_lines(
            f"{cfg.base_url}/messages",
            headers=_headers(cfg),
            payload=payload,
            timeout=float(cfg.timeout or 300),
            label=INFO.title,
            secret=cfg.api_key,
        )
        for ev in http.sse_events(lines):
            kind = ev.get("type")
            if kind == "message_start":
                u = (ev.get("message") or {}).get("usage") or {}
                usage.input_tokens = int(u.get("input_tokens") or 0)
                usage.output_tokens = int(u.get("output_tokens") or 0)
            elif kind == "content_block_delta":
                d = ev.get("delta") or {}
                if d.get("type") == "text_delta" and d.get("text"):
                    parts.append(d["text"])
                    if on_token:
                        on_token(d["text"])
            elif kind == "message_delta":
                finish = str((ev.get("delta") or {}).get("stop_reason") or finish)
                usage.output_tokens = int((ev.get("usage") or {}).get("output_tokens") or usage.output_tokens)
            elif kind == "error":
                err = ev.get("error") or {}
                raise LLMError(f"Anthropic: {redact(str(err.get('message') or err)[:300], cfg.api_key)}")
        return self._done(cfg, "".join(parts), finish, usage, t0)

    @staticmethod
    def _done(cfg: ProviderConfig, text: str, finish: str, usage: Usage, t0: float) -> Completion:
        if not text.strip():
            raise InvalidResponseError(
                "Anthropic returned an empty reply" + (" (hit max tokens)" if finish == "max_tokens" else "")
            )
        return Completion(text, usage, cfg.provider, cfg.model, finish, int((time.monotonic() - t0) * 1000))

    def list_models(self, cfg: ProviderConfig) -> list[ModelInfo]:
        if not cfg.api_key:
            raise ConfigError("Anthropic needs an API key before models can be listed")
        data = http.request_json(
            f"{cfg.base_url}/models?limit=100",
            headers=_headers(cfg),
            timeout=30,
            label=INFO.title,
            secret=cfg.api_key,
        )
        return [
            ModelInfo(str(m["id"]), str(m.get("display_name") or ""))
            for m in data.get("data", [])
            if isinstance(m, dict) and m.get("id")
        ]


register(INFO, AnthropicAdapter())
