"""Calling the model: retry with backoff, fallback chain, model auto-pick, connection test."""

from __future__ import annotations

import contextlib
import dataclasses
import random
import re
import time
from collections.abc import Callable, Sequence
from typing import Any

from .errors import ConfigError, InvalidResponseError, LLMError, ModelNotFoundError
from .providers import adapter_for
from .types import Completion, ModelInfo, ProviderConfig, ProviderInfo

EventCallback = Callable[[dict[str, Any]], None]
TokenCallback = Callable[[str], None]

# Tests replace this to avoid real sleeping.
sleep: Callable[[float], None] = time.sleep


def list_models(cfg: ProviderConfig) -> list[ModelInfo]:
    """Models the provider says this key can use (raises LLMError)."""
    if cfg.provider == "offline":
        return []
    return adapter_for(cfg.info).list_models(cfg)


def pick_model(info: ProviderInfo, models: Sequence[ModelInfo]) -> str:
    """Choose the best model from a live list using the provider's preference patterns."""
    ids = sorted((m.id for m in models), reverse=True)  # newest version first on ties
    for pattern in info.prefer:
        rx = re.compile(pattern, re.I)
        for mid in ids:
            if rx.search(mid):
                return mid
    return ids[0] if ids else ""


def _with_model(cfg: ProviderConfig, emit: EventCallback) -> ProviderConfig:
    models = list_models(cfg)
    pick = pick_model(cfg.info, models)
    if not pick:
        raise ModelNotFoundError(f"{cfg.info.title}: no models available for this key. Pick one manually.")
    emit({"type": "model", "provider": cfg.provider, "from": cfg.model, "to": pick})
    return dataclasses.replace(cfg, model=pick)


def _attempt(
    cfg: ProviderConfig, messages: list[dict], on_token: TokenCallback | None, emit: EventCallback, last: bool
) -> Completion:
    info = cfg.info
    if cfg.provider == "offline":
        raise ConfigError("the offline provider does not call an LLM")
    if not cfg.model and info.protocol != "azure":
        cfg = _with_model(cfg, emit)
    adapter = adapter_for(info)
    retries, picked = 0, False
    cap = 60.0 if last else 15.0
    while True:
        streamed = False

        def tok(t: str) -> None:
            nonlocal streamed
            streamed = True
            if on_token:
                on_token(t)

        try:
            comp = adapter.chat(cfg, messages, tok if on_token else None)
            comp.retries = retries
            return comp
        except ModelNotFoundError:
            if cfg.model_is_default and not picked and info.protocol != "azure":
                picked = True
                cfg = _with_model(cfg, emit)  # the built-in default is gone: use what the key can see
                continue
            raise
        except LLMError as e:
            if streamed:
                emit({"type": "reset"})
            if not e.retryable or retries >= cfg.retries:
                raise
            if e.retry_after is not None:
                if e.retry_after > cap:
                    raise
                wait = e.retry_after + 0.5
            else:
                wait = min(2.0**retries + random.random(), cap)
            retries += 1
            emit(
                {
                    "type": "retry",
                    "provider": cfg.provider,
                    "kind": e.kind,
                    "attempt": retries,
                    "wait": round(wait, 1),
                    "message": str(e)[:200],
                }
            )
            sleep(wait)


def generate(
    chain: ProviderConfig | Sequence[ProviderConfig],
    messages: list[dict],
    on_token: TokenCallback | None = None,
    on_event: EventCallback | None = None,
) -> Completion:
    """Ask the first provider; on failure (after retries) fall through to the next one.

    ``on_token`` receives streamed text; ``on_event`` receives progress events
    (``provider``, ``retry``, ``fallback``, ``model``, ``reset``)."""
    cfgs = [chain] if isinstance(chain, ProviderConfig) else list(chain)
    if not cfgs:
        raise ConfigError("no provider configured")
    emit: EventCallback = on_event or (lambda _e: None)
    failed: list[dict[str, str]] = []
    for i, cfg in enumerate(cfgs):
        last = i == len(cfgs) - 1
        emit({"type": "provider", "provider": cfg.provider, "model": cfg.model, "position": i, "total": len(cfgs)})
        try:
            comp = _attempt(cfg, messages, on_token, emit, last)
        except LLMError as e:
            failed.append({"provider": cfg.provider, "model": cfg.model, "kind": e.kind, "error": str(e)[:300]})
            if last:
                e.failed = failed
                raise
            nxt = cfgs[i + 1]
            emit(
                {
                    "type": "fallback",
                    "from": cfg.provider,
                    "to": nxt.provider,
                    "kind": e.kind,
                    "message": str(e)[:200],
                }
            )
            continue
        comp.failed = failed
        return comp
    raise ConfigError("no provider configured")  # pragma: no cover


def test_connection(cfg: ProviderConfig) -> dict[str, Any]:
    """Check key, URL and model with the cheapest possible calls. Never raises."""
    t0 = time.monotonic()

    def result(ok: bool, message: str, **extra: Any) -> dict[str, Any]:
        return {
            "ok": ok,
            "message": message,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "models": [],
            "model_found": None,
            "kind": "",
            **extra,
        }

    if cfg.provider == "offline":
        return result(True, "Offline mode needs no connection.")
    info = cfg.info
    try:
        try:
            models = list_models(cfg)
        except LLMError as e:
            if e.kind in ("auth", "config", "network", "timeout", "quota"):
                raise
            models = []  # no usable model list: fall back to a tiny chat below
        if models:
            ids = [m.id for m in models]
            found = (cfg.model in ids) if cfg.model and not cfg.model_is_default else None
            if cfg.model_is_default and cfg.model:
                found = cfg.model in ids
            msg = f"Connected to {info.title}. {len(ids)} models available."
            if found is False:
                alt = pick_model(info, models)
                msg += f" Model '{cfg.model}' was not in the list" + (f" - try '{alt}'." if alt else ".")
            return result(True, msg, models=ids[:500], model_found=found)
        if not cfg.model:
            return result(False, f"{info.title}: connected, but no model is chosen.", kind="config")
        # Reachable even if the model produced no text within the tiny budget.
        with contextlib.suppress(InvalidResponseError):
            adapter_for(info).chat(
                dataclasses.replace(cfg, max_tokens=256, retries=0), [{"role": "user", "content": "Reply with: ok"}]
            )
        return result(True, f"Connected to {info.title}; model '{cfg.model}' answered.", model_found=True)
    except LLMError as e:
        return result(False, str(e), kind=e.kind)


test_connection.__test__ = False  # type: ignore[attr-defined]  # not a pytest test, despite the name
