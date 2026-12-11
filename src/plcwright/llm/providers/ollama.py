"""Ollama (local, native /api/chat with NDJSON streaming)."""

from __future__ import annotations

import json
import time

from .. import http
from ..errors import ConfigError, InvalidResponseError, LLMError
from ..types import Completion, ModelInfo, ProviderConfig, ProviderInfo, Usage
from . import register
from .base import TokenCallback

INFO = ProviderInfo(
    "ollama",
    "Ollama (local)",
    "ollama",
    default_model="qwen2.5-coder:7b",
    default_base_url="http://localhost:11434",
    needs_key=False,
    base_url_env="OLLAMA_HOST",
    model_env="OLLAMA_MODEL",
    help="Runs fully on your computer: install Ollama, then `ollama pull qwen2.5-coder:7b`.",
    signup_url="https://ollama.com",
    free_tier="Free, runs locally.",
    timeout=600,
    local=True,
    prefer=(r"coder", r"qwen", r"llama", r"."),
)


class OllamaAdapter:
    def chat(self, cfg: ProviderConfig, messages: list[dict], on_token: TokenCallback | None = None) -> Completion:
        if not cfg.model:
            raise ConfigError("Ollama: choose a model (run `ollama list`)")
        t0 = time.monotonic()
        options: dict = {"num_predict": cfg.max_tokens or 4096}
        if cfg.temperature is not None:
            options["temperature"] = cfg.temperature
        payload = {"model": cfg.model, "messages": messages, "stream": True, "options": options}
        parts: list[str] = []
        usage = Usage()
        finish = ""
        try:
            for line in http.stream_lines(
                f"{cfg.base_url}/api/chat", payload=payload, timeout=float(cfg.timeout or 600), label=INFO.title
            ):
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("error"):
                    msg = str(ev["error"])[:300]
                    if "not found" in msg.lower():
                        from ..errors import ModelNotFoundError

                        raise ModelNotFoundError(f"Ollama: {msg}. Run `ollama pull {cfg.model}`.")
                    raise LLMError(f"Ollama: {msg}")
                piece = (ev.get("message") or {}).get("content") or ""
                if piece:
                    parts.append(piece)
                    if on_token:
                        on_token(piece)
                if ev.get("done"):
                    usage = Usage(int(ev.get("prompt_eval_count") or 0), int(ev.get("eval_count") or 0))
                    finish = str(ev.get("done_reason") or "stop")
        except LLMError as e:
            if e.kind == "model_not_found" and "ollama pull" not in str(e):
                raise type(e)(f"Ollama: model '{cfg.model}' is not installed. Run `ollama pull {cfg.model}`.") from None
            if e.kind == "network":
                raise type(e)(f"{e} - is Ollama running? Start it with `ollama serve`.") from None
            raise
        text = "".join(parts)
        if not text.strip():
            raise InvalidResponseError("Ollama returned an empty reply")
        return Completion(text, usage, cfg.provider, cfg.model, finish, int((time.monotonic() - t0) * 1000))

    def list_models(self, cfg: ProviderConfig) -> list[ModelInfo]:
        data = http.request_json(f"{cfg.base_url}/api/tags", timeout=10, label=INFO.title)
        return sorted(
            (ModelInfo(str(m["name"])) for m in data.get("models", []) if isinstance(m, dict) and m.get("name")),
            key=lambda m: m.id,
        )


register(INFO, OllamaAdapter())
