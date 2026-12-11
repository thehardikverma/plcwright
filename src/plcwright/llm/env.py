"""Build provider configs from environment variables (CLI and server defaults)."""

from __future__ import annotations

import os
from collections.abc import Mapping

from .errors import ConfigError
from .providers import PROVIDERS
from .types import ProviderConfig, ProviderInfo

# Which provider the CLI picks when PLCWRIGHT_PROVIDER is not set: first one with a key.
AUTO_ORDER = ("gemini", "groq", "openai", "anthropic", "xai", "mistral", "deepseek", "openrouter", "together", "azure")


def key_from_env(info: ProviderInfo, env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    for var in (info.key_env, *info.key_env_alt):
        if var and env.get(var):
            return env[var].strip()
    return ""


def _float(env: Mapping[str, str], name: str) -> float | None:
    v = env.get(name, "").strip()
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        raise ConfigError(f"{name} must be a number") from None


def config_from_env(
    provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ProviderConfig:
    """Config for ``provider`` (default: PLCWRIGHT_PROVIDER, else the first provider that has a key,
    else Ollama if OLLAMA_HOST is set, else offline)."""
    env = os.environ if env is None else env
    p = (provider or env.get("PLCWRIGHT_PROVIDER", "")).strip().lower()
    if not p:
        for cand in AUTO_ORDER:
            if key_from_env(PROVIDERS[cand], env) and (cand != "azure" or env.get("AZURE_OPENAI_ENDPOINT")):
                p = cand
                break
        else:
            p = "ollama" if env.get("OLLAMA_HOST") else "offline"
    if p not in PROVIDERS:
        raise ConfigError(f"unknown provider '{p}'. Choose: {', '.join(PROVIDERS)}")
    info = PROVIDERS[p]
    m = model or env.get("PLCWRIGHT_MODEL") or (env.get(info.model_env, "") if info.model_env else "")
    b = base_url or (env.get(info.base_url_env, "") if info.base_url_env else "")
    if info.protocol == "ollama" and b and not b.startswith("http"):
        b = "http://" + b
    mt = _float(env, "PLCWRIGHT_MAX_TOKENS")
    return ProviderConfig(
        p,
        key_from_env(info, env),
        m or "",
        b or "",
        temperature=_float(env, "PLCWRIGHT_TEMPERATURE") if env.get("PLCWRIGHT_TEMPERATURE") else 0.2,
        max_tokens=int(mt) if mt else None,
        timeout=_float(env, "PLCWRIGHT_TIMEOUT"),
        reasoning_effort=env.get("PLCWRIGHT_REASONING_EFFORT", ""),
        api_version=env.get("AZURE_OPENAI_API_VERSION", "") if p == "azure" else "",
    )


def parse_fallbacks(spec: str, template: ProviderConfig | None = None) -> list[ProviderConfig]:
    """'groq,gemini:gemini-2.5-flash' -> configs with keys from the environment."""
    out = []
    for item in (s.strip() for s in (spec or "").split(",")):
        if not item:
            continue
        name, _, mdl = item.partition(":")
        cfg = config_from_env(name.strip().lower(), mdl.strip() or None)
        if template is not None:
            cfg.temperature, cfg.max_tokens = template.temperature, template.max_tokens
        out.append(cfg)
    return out
