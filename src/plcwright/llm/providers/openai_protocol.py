"""The OpenAI chat-completions protocol, spoken by most providers.

Handles the differences between plain chat models and reasoning models
(o-series / GPT-5 class): ``max_completion_tokens`` instead of ``max_tokens``,
no ``temperature``, a ``developer`` role and ``reasoning_effort``. Unknown
parameter rejections are handled by dropping or swapping the parameter and retrying."""

from __future__ import annotations

import re
import time
from typing import Any

from .. import http
from ..errors import BadRequestError, ConfigError, InvalidResponseError, LLMError
from ..types import Completion, ModelInfo, ProviderConfig, ProviderInfo, Usage, redact
from .base import TokenCallback

_RESTRICTED = re.compile(r"^(?:o\d|gpt-5)(?!.*chat)", re.I)
_THINKING = re.compile(r"reasoner|gpt-oss|qwen3|\br1\b|thinking|magistral|\bo\d", re.I)


def is_restricted(cfg: ProviderConfig) -> bool:
    """OpenAI reasoning models reject temperature and max_tokens."""
    return cfg.provider in ("openai", "azure") and bool(_RESTRICTED.match(cfg.model))


def default_max_tokens(cfg: ProviderConfig) -> int:
    if cfg.max_tokens:
        return cfg.max_tokens
    if cfg.info.default_max_tokens:
        return cfg.info.default_max_tokens
    return 16000 if is_restricted(cfg) else 8192 if _THINKING.search(cfg.model) else 4096


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # e.g. Mistral returns typed chunks
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") in (None, "text"))
    return ""


def _usage_of(u: Any) -> Usage:
    if not isinstance(u, dict):
        return Usage()
    det = u.get("completion_tokens_details") or {}
    cost = u.get("cost")
    return Usage(
        int(u.get("prompt_tokens") or u.get("input_tokens") or 0),
        int(u.get("completion_tokens") or u.get("output_tokens") or 0),
        int(det.get("reasoning_tokens") or 0) if isinstance(det, dict) else 0,
        float(cost) if isinstance(cost, (int, float)) else None,
    )


class OpenAIAdapter:
    # -- hooks that Azure overrides ------------------------------------------------
    def url(self, cfg: ProviderConfig) -> str:
        return f"{cfg.base_url}/chat/completions"

    def models_url(self, cfg: ProviderConfig) -> str:
        return f"{cfg.base_url}/models"

    def headers(self, cfg: ProviderConfig) -> dict[str, str]:
        h = dict(cfg.info.headers)
        if cfg.api_key:
            h["Authorization"] = f"Bearer {cfg.api_key}"
        return h

    def check(self, cfg: ProviderConfig) -> None:
        info = cfg.info
        if not cfg.base_url:
            raise ConfigError(f"{info.title}: set the base URL")
        if not cfg.model:
            raise ConfigError(f"{info.title}: choose a model (use 'Refresh models' to list what your key can use)")
        if info.needs_key and not cfg.api_key:
            hint = f" Get one at {info.signup_url}" if info.signup_url else ""
            raise ConfigError(f"{info.title} needs an API key.{hint}")

    # -- payload --------------------------------------------------------------------
    def payload(self, cfg: ProviderConfig, messages: list[dict], stream: bool) -> dict[str, Any]:
        info: ProviderInfo = cfg.info
        restricted = is_restricted(cfg)
        msgs = [{**m, "role": "developer"} if restricted and m["role"] == "system" else dict(m) for m in messages]
        p: dict[str, Any] = {"model": cfg.model, "messages": msgs}
        p[info.token_param if not restricted else "max_completion_tokens"] = default_max_tokens(cfg)
        if cfg.temperature is not None and not restricted:
            p["temperature"] = cfg.temperature
        if cfg.reasoning_effort and (restricted or info.supports_effort):
            p["reasoning_effort"] = cfg.reasoning_effort
        if stream:
            p["stream"] = True
            p["stream_options"] = {"include_usage": True}
        p.update(dict(info.extra_payload))
        return p

    @staticmethod
    def adapt(payload: dict[str, Any], error: str) -> bool:
        """Edit the payload after a provider rejected a parameter. True if changed."""
        e = error.lower()
        if "stream_options" in e and "stream_options" in payload:
            del payload["stream_options"]
        elif "temperature" in e and "temperature" in payload:
            del payload["temperature"]
        elif "reasoning_effort" in e and "reasoning_effort" in payload:
            del payload["reasoning_effort"]
        elif "max_completion_tokens" in e and "max_tokens" in payload:
            payload["max_completion_tokens"] = payload.pop("max_tokens")
        elif "max_tokens" in e and "max_completion_tokens" in payload:
            payload["max_tokens"] = payload.pop("max_completion_tokens")
        elif "developer" in e and any(m["role"] == "developer" for m in payload["messages"]):
            payload["messages"] = [
                {**m, "role": "system"} if m["role"] == "developer" else m for m in payload["messages"]
            ]
        else:
            return False
        return True

    # -- calls ----------------------------------------------------------------------
    def chat(self, cfg: ProviderConfig, messages: list[dict], on_token: TokenCallback | None = None) -> Completion:
        self.check(cfg)
        stream = on_token is not None
        payload = self.payload(cfg, messages, stream)
        t0 = time.monotonic()
        for _ in range(4):
            try:
                if stream:
                    assert on_token is not None
                    return self._stream(cfg, payload, on_token, t0)
                return self._once(cfg, payload, t0)
            except BadRequestError as e:
                if not self.adapt(payload, str(e)):
                    raise
        raise BadRequestError(f"{cfg.info.title}: the provider rejected the request parameters")

    def _once(self, cfg: ProviderConfig, payload: dict[str, Any], t0: float) -> Completion:
        data = http.request_json(
            self.url(cfg),
            headers=self.headers(cfg),
            payload=payload,
            timeout=float(cfg.timeout or 120),
            label=cfg.info.title,
            secret=cfg.api_key,
        )
        try:
            choice = data["choices"][0]
            text = _text_of(choice["message"].get("content"))
        except (KeyError, IndexError, TypeError, AttributeError):
            raise InvalidResponseError(f"{cfg.info.title}: unexpected response: {str(data)[:200]}") from None
        finish = str(choice.get("finish_reason") or "")
        return self._done(cfg, text, finish, _usage_of(data.get("usage")), t0)

    def _stream(self, cfg: ProviderConfig, payload: dict[str, Any], on_token: TokenCallback, t0: float) -> Completion:
        parts: list[str] = []
        usage, finish = Usage(), ""
        lines = http.stream_lines(
            self.url(cfg),
            headers=self.headers(cfg),
            payload=payload,
            timeout=float(cfg.timeout or 120),
            label=cfg.info.title,
            secret=cfg.api_key,
        )
        for ev in http.sse_events(lines):
            if ev.get("error"):
                raise LLMError(f"{cfg.info.title}: {redact(str(ev['error'])[:300], cfg.api_key)}")
            for ch in ev.get("choices") or []:
                piece = _text_of((ch.get("delta") or {}).get("content"))
                if piece:
                    parts.append(piece)
                    on_token(piece)
                finish = str(ch.get("finish_reason") or finish)
            if ev.get("usage"):
                usage = _usage_of(ev["usage"])
        return self._done(cfg, "".join(parts), finish, usage, t0)

    @staticmethod
    def _done(cfg: ProviderConfig, text: str, finish: str, usage: Usage, t0: float) -> Completion:
        if not text.strip():
            why = (
                "the model used its whole token budget before answering - raise Max tokens or lower reasoning effort"
                if finish == "length"
                else "the model returned an empty reply"
            )
            raise InvalidResponseError(f"{cfg.info.title}: {why}")
        return Completion(text, usage, cfg.provider, cfg.model, finish, int((time.monotonic() - t0) * 1000))

    def list_models(self, cfg: ProviderConfig) -> list[ModelInfo]:
        if cfg.info.needs_key and not cfg.api_key:
            raise ConfigError(f"{cfg.info.title} needs an API key before models can be listed")
        data = http.request_json(
            self.models_url(cfg),
            headers=self.headers(cfg),
            timeout=min(float(cfg.timeout or 30), 30),
            label=cfg.info.title,
            secret=cfg.api_key,
        )
        rows = data.get("data") or data.get("models") or []
        out = []
        for r in rows:
            if isinstance(r, dict) and r.get("id"):
                out.append(ModelInfo(str(r["id"]), str(r.get("name") or r.get("display_name") or ""), _ctx(r)))
            elif isinstance(r, str):
                out.append(ModelInfo(r))
        return sorted((m for m in out if _is_chat_model(m.id)), key=lambda m: m.id)


def _ctx(r: dict[str, Any]) -> int | None:
    for k in ("context_window", "context_length", "max_context_length", "max_model_len"):
        if isinstance(r.get(k), int):
            return int(r[k])
    return None


_NON_CHAT = re.compile(
    r"embed|whisper|tts|transcribe|moderation|guard|safeguard|dall-e|gpt-image|image|audio|realtime|speech|orpheus"
    r"|rerank|sora|davinci|babbage|^ft:",
    re.I,
)


def _is_chat_model(model_id: str) -> bool:
    return not _NON_CHAT.search(model_id)
