"""Google Gemini via the Generative Language API. The key goes in a header, never in the URL."""

from __future__ import annotations

import json
import time
from typing import Any

from .. import http
from ..errors import ConfigError, InvalidResponseError, LLMError
from ..types import Completion, ModelInfo, ProviderConfig, ProviderInfo, Usage, redact
from . import register
from .base import TokenCallback

INFO = ProviderInfo(
    "gemini",
    "Google Gemini",
    "gemini",
    default_model="gemini-flash-latest",
    default_base_url="https://generativelanguage.googleapis.com/v1beta",
    key_env="GEMINI_API_KEY",
    key_env_alt=("GOOGLE_API_KEY",),
    base_url_env="GEMINI_BASE_URL",
    model_env="GEMINI_MODEL",
    help="Gemini models from Google AI Studio.",
    signup_url="https://aistudio.google.com/apikey",
    free_tier="Free tier with rate limits (no card needed).",
    timeout=180,
    prefer=(r"gemini-flash-latest", r"gemini-2\.5-flash$", r"gemini-2\.5-pro", r"gemini-.*flash"),
)


def _payload(cfg: ProviderConfig, messages: list[dict]) -> dict[str, Any]:
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    contents = [
        {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
        for m in messages
        if m["role"] != "system"
    ]
    gen: dict[str, Any] = {"maxOutputTokens": cfg.max_tokens or 16000}
    if cfg.temperature is not None:
        gen["temperature"] = cfg.temperature
    p: dict[str, Any] = {"contents": contents, "generationConfig": gen}
    if system:
        p["systemInstruction"] = {"parts": [{"text": system}]}
    return p


def _text(ev: dict[str, Any]) -> str:
    cands = ev.get("candidates") or []
    if not cands:
        return ""
    parts = (cands[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))


def _usage(ev: dict[str, Any]) -> Usage | None:
    u = ev.get("usageMetadata")
    if not isinstance(u, dict):
        return None
    think = int(u.get("thoughtsTokenCount") or 0)
    return Usage(int(u.get("promptTokenCount") or 0), int(u.get("candidatesTokenCount") or 0) + think, think)


class GeminiAdapter:
    def chat(self, cfg: ProviderConfig, messages: list[dict], on_token: TokenCallback | None = None) -> Completion:
        if not cfg.api_key:
            raise ConfigError(f"Gemini needs an API key (free at {INFO.signup_url})")
        if not cfg.model:
            raise ConfigError("Gemini: choose a model")
        model = cfg.model.removeprefix("models/")
        headers = {"x-goog-api-key": cfg.api_key}
        payload = _payload(cfg, messages)
        t0 = time.monotonic()
        timeout = float(cfg.timeout or 180)
        if on_token is None:
            data = http.request_json(
                f"{cfg.base_url}/models/{model}:generateContent",
                headers=headers,
                payload=payload,
                timeout=timeout,
                label=INFO.title,
                secret=cfg.api_key,
            )
            return self._done(cfg, [data], t0, _text(data))
        events: list[dict[str, Any]] = []
        parts: list[str] = []
        for ev in http.sse_events(
            http.stream_lines(
                f"{cfg.base_url}/models/{model}:streamGenerateContent?alt=sse",
                headers=headers,
                payload=payload,
                timeout=timeout,
                label=INFO.title,
                secret=cfg.api_key,
            )
        ):
            if ev.get("error"):
                raise LLMError(f"Gemini: {redact(json.dumps(ev['error'])[:300], cfg.api_key)}")
            events.append(ev)
            piece = _text(ev)
            if piece:
                parts.append(piece)
                on_token(piece)
        return self._done(cfg, events, t0, "".join(parts))

    @staticmethod
    def _done(cfg: ProviderConfig, events: list[dict[str, Any]], t0: float, text: str) -> Completion:
        usage, finish = Usage(), ""
        for ev in events:
            usage = _usage(ev) or usage
            c = (ev.get("candidates") or [{}])[0]
            finish = str(c.get("finishReason") or finish)
        if not text.strip():
            fb = next((e.get("promptFeedback") for e in events if e.get("promptFeedback")), "")
            raise InvalidResponseError(f"Gemini returned no text (finish: {finish or 'unknown'} {fb})".strip())
        return Completion(text, usage, cfg.provider, cfg.model, finish, int((time.monotonic() - t0) * 1000))

    def list_models(self, cfg: ProviderConfig) -> list[ModelInfo]:
        if not cfg.api_key:
            raise ConfigError("Gemini needs an API key before models can be listed")
        data = http.request_json(
            f"{cfg.base_url}/models?pageSize=200",
            headers={"x-goog-api-key": cfg.api_key},
            timeout=30,
            label=INFO.title,
            secret=cfg.api_key,
        )
        out = []
        for m in data.get("models", []):
            if "generateContent" in (m.get("supportedGenerationMethods") or []):
                out.append(
                    ModelInfo(
                        str(m["name"]).removeprefix("models/"),
                        str(m.get("displayName") or ""),
                        m.get("inputTokenLimit"),
                    )
                )
        return sorted(out, key=lambda m: m.id)


register(INFO, GeminiAdapter())
