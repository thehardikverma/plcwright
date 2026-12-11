"""Bring-your-own-key LLM providers using only the Python standard library.

Keys are passed in per request (web UI) or read from environment variables
(CLI). They are never written to disk or logged, and are redacted from any
error message we produce."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field


class LLMError(Exception):
    pass


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    title: str
    needs_key: bool
    default_model: str
    default_base_url: str
    key_env: str = ""
    help: str = ""


PROVIDERS: dict[str, ProviderInfo] = {
    p.id: p
    for p in [
        ProviderInfo(
            "offline",
            "Offline examples (no key)",
            False,
            "",
            "",
            help="Matches your task to a built-in, tested example program. No network, no key.",
        ),
        ProviderInfo(
            "gemini",
            "Google Gemini",
            True,
            "gemini-flash-latest",
            "https://generativelanguage.googleapis.com/v1beta",
            "GEMINI_API_KEY",
            "Free tier key from https://aistudio.google.com/apikey",
        ),
        ProviderInfo(
            "groq",
            "Groq",
            True,
            "openai/gpt-oss-120b",
            "https://api.groq.com/openai/v1",
            "GROQ_API_KEY",
            "Free tier key from https://console.groq.com/keys",
        ),
        ProviderInfo(
            "openai",
            "OpenAI-compatible",
            True,
            "",
            "https://api.openai.com/v1",
            "OPENAI_API_KEY",
            "Any OpenAI-compatible endpoint (OpenAI, OpenRouter, LM Studio, vLLM, ...). Set base URL + model.",
        ),
        ProviderInfo(
            "ollama",
            "Ollama (local)",
            False,
            "qwen2.5-coder:7b",
            "http://localhost:11434",
            "",
            "Runs fully on your computer: install Ollama, then `ollama pull qwen2.5-coder:7b`.",
        ),
    ]
}


@dataclass
class ProviderConfig:
    provider: str = "offline"
    api_key: str = field(default="", repr=False)  # never shown in repr/logs
    model: str = ""
    base_url: str = ""
    temperature: float = 0.2
    timeout: float = 120.0

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise LLMError(f"unknown provider '{self.provider}'. Choose: {', '.join(PROVIDERS)}")
        info = PROVIDERS[self.provider]
        self.model = (self.model or info.default_model).strip()
        self.base_url = (self.base_url or info.default_base_url).strip().rstrip("/")
        self.api_key = (self.api_key or "").strip()

    def public(self) -> dict:
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "has_key": bool(self.api_key),
        }


def config_from_env(
    provider: str | None = None, model: str | None = None, base_url: str | None = None
) -> ProviderConfig:
    """Build a config from environment variables. Without an explicit provider,
    use PLCWRIGHT_PROVIDER, else the first provider with a key, else offline."""
    env = os.environ
    p = provider or env.get("PLCWRIGHT_PROVIDER", "").strip().lower()
    if not p:
        for cand, var in (("gemini", "GEMINI_API_KEY"), ("groq", "GROQ_API_KEY"), ("openai", "OPENAI_API_KEY")):
            if env.get(var):
                p = cand
                break
        else:
            p = "ollama" if env.get("OLLAMA_HOST") else "offline"
    key = {
        "gemini": env.get("GEMINI_API_KEY", ""),
        "groq": env.get("GROQ_API_KEY", ""),
        "openai": env.get("OPENAI_API_KEY", ""),
    }.get(p, "")
    m = (
        model
        or env.get("PLCWRIGHT_MODEL")
        or {"openai": env.get("OPENAI_MODEL", ""), "ollama": env.get("OLLAMA_MODEL", "")}.get(p, "")
    )
    b = base_url or {"openai": env.get("OPENAI_BASE_URL", ""), "ollama": env.get("OLLAMA_HOST", "")}.get(p, "")
    if p == "ollama" and b and not b.startswith("http"):
        b = "http://" + b
    return ProviderConfig(p, key, m or "", b or "")


def redact(text: str, secret: str) -> str:
    if secret:
        text = text.replace(secret, "***")
    return re.sub(r"(key=|Bearer\s+)[A-Za-z0-9_\-.]{8,}", r"\1***", text)


def _post(url: str, payload: dict, headers: dict, timeout: float, secret: str) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "plcwright", **headers},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:600]
        hint = {
            401: "the API key was rejected",
            403: "access denied - check the key and model",
            404: "endpoint or model not found - check base URL and model name",
            429: "rate limited / free-tier quota reached - wait a minute or switch provider",
        }.get(e.code, "")
        raise LLMError(redact(f"HTTP {e.code}{' (' + hint + ')' if hint else ''}: {body}", secret)) from None
    except urllib.error.URLError as e:
        raise LLMError(redact(f"cannot reach {url.split('?')[0]}: {e.reason}", secret)) from None
    except (TimeoutError, OSError) as e:
        raise LLMError(redact(f"request failed: {e}", secret)) from None
    except json.JSONDecodeError:
        raise LLMError("provider returned invalid JSON") from None


def _openai_chat(cfg: ProviderConfig, messages: list[dict]) -> str:
    if not cfg.model:
        raise LLMError("set a model name for the OpenAI-compatible endpoint (e.g. the id your provider lists)")
    if not cfg.api_key and not cfg.base_url.startswith(("http://localhost", "http://127.0.0.1")):
        raise LLMError(f"{PROVIDERS[cfg.provider].title} needs an API key")
    data = _post(
        f"{cfg.base_url}/chat/completions",
        {"model": cfg.model, "messages": messages, "temperature": cfg.temperature},
        {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {},
        cfg.timeout,
        cfg.api_key,
    )
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise LLMError(redact(f"unexpected response: {str(data)[:300]}", cfg.api_key)) from None


def _gemini(cfg: ProviderConfig, messages: list[dict]) -> str:
    if not cfg.api_key:
        raise LLMError("Gemini needs an API key (free at https://aistudio.google.com/apikey)")
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    contents = [
        {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
        for m in messages
        if m["role"] != "system"
    ]
    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": {"temperature": cfg.temperature},
    }
    # Key goes in a header, never in the URL, so it can't leak into logs.
    data = _post(
        f"{cfg.base_url}/models/{cfg.model}:generateContent",
        payload,
        {"x-goog-api-key": cfg.api_key},
        cfg.timeout,
        cfg.api_key,
    )
    try:
        return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
    except (KeyError, IndexError, TypeError):
        reason = data.get("promptFeedback") or data.get("candidates", [{}])[0].get("finishReason", "")
        raise LLMError(f"Gemini returned no text ({reason})") from None


def _ollama(cfg: ProviderConfig, messages: list[dict]) -> str:
    data = _post(
        f"{cfg.base_url}/api/chat",
        {"model": cfg.model, "messages": messages, "stream": False, "options": {"temperature": cfg.temperature}},
        {},
        cfg.timeout,
        "",
    )
    try:
        return data["message"]["content"]
    except (KeyError, TypeError):
        raise LLMError(f"unexpected Ollama response: {str(data)[:300]}") from None


def generate(cfg: ProviderConfig, messages: list[dict]) -> str:
    """Send chat messages to the configured provider and return the reply text."""
    if cfg.provider in ("groq", "openai"):
        return _openai_chat(cfg, messages)
    if cfg.provider == "gemini":
        return _gemini(cfg, messages)
    if cfg.provider == "ollama":
        return _ollama(cfg, messages)
    raise LLMError(f"provider {cfg.provider} does not call an LLM")


_FENCE = re.compile(r"```[a-zA-Z0-9_+-]*\s*\n(.*?)```", re.S)
_PROG = re.compile(r"PROGRAM\s+\w+.*?END_PROGRAM", re.S | re.I)


def extract_code(reply: str) -> str:
    """Pull the PROGRAM out of an LLM reply (fenced block or bare text)."""
    for block in _FENCE.findall(reply or ""):
        m = _PROG.search(block)
        if m:
            return m.group(0).strip() + "\n"
    m = _PROG.search(reply or "")
    if m:
        return m.group(0).strip() + "\n"
    raise LLMError("the model's reply did not contain a PROGRAM ... END_PROGRAM block")
