"""Shared fixtures: every test is hermetic (no real keys from the environment, no network)."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    from plcwright.llm import PROVIDERS, chain, http

    for var in list(os.environ):
        if var.startswith(("PLCWRIGHT_", "AZURE_OPENAI_", "OPENAI_", "OLLAMA_", "LMSTUDIO_")):
            monkeypatch.delenv(var)
    for info in PROVIDERS.values():
        for var in (info.key_env, *info.key_env_alt, info.base_url_env, info.model_env):
            if var:
                monkeypatch.delenv(var, raising=False)

    def no_network(req, timeout):  # pragma: no cover - only runs if a test forgets to fake the network
        raise AssertionError(f"test tried to use the network: {req.full_url}")

    monkeypatch.setattr(http, "_urlopen", no_network)
    monkeypatch.setattr(chain, "sleep", lambda s: None)


@pytest.fixture
def net(monkeypatch):
    """Fake network: ``net.on("url part", response)``; every request is recorded in ``net.requests``."""
    from fakes import FakeNet
    from plcwright.llm import http

    n = FakeNet()
    monkeypatch.setattr(http, "_urlopen", n)
    return n
