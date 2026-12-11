"""Retry/backoff, fallback chain, model auto-pick, connection test, env config, pricing, code extraction."""

import json

import pytest

from fakes import http_error, seq, sse
from plcwright.llm import (
    AuthError,
    ConfigError,
    InvalidResponseError,
    LLMError,
    ModelInfo,
    ModelNotFoundError,
    ProviderConfig,
    RateLimitError,
    Usage,
    config_from_env,
    estimate_cost,
    extract_code,
    generate,
    parse_fallbacks,
    pick_model,
)
from plcwright.llm import chain as C
from plcwright.llm import test_connection as check_connection
from plcwright.llm.pricing import price_for

MSGS = [{"role": "user", "content": "hi"}]
OK = {
    "choices": [{"message": {"content": "PROGRAM A\nEND_PROGRAM"}}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 2},
}
GROQ = lambda **kw: ProviderConfig("groq", "gsk-key-0001", **kw)  # noqa: E731


@pytest.fixture
def sleeps(monkeypatch):
    waited: list[float] = []
    monkeypatch.setattr(C, "sleep", waited.append)
    return waited


# --- retry with backoff -----------------------------------------------------------------------
def test_rate_limit_waits_for_the_time_the_provider_asks(net, sleeps):
    msg = {"error": {"message": "Rate limit reached ... Please try again in 6.5s."}}
    net.on("/chat/completions", seq(http_error(429, msg), OK))
    events: list[dict] = []
    comp = generate(GROQ(), MSGS, on_event=events.append)
    assert comp.text.startswith("PROGRAM") and comp.retries == 1
    assert sleeps == [7.0]  # 6.5 s + 0.5 s margin
    assert [e["type"] for e in events] == ["provider", "retry"] and events[1]["kind"] == "rate_limit"


def test_retry_after_header_and_exponential_backoff_for_5xx(net, sleeps):
    net.on(
        "/chat/completions",
        seq(http_error(429, "slow down", {"retry-after": "2"}), http_error(503, "busy"), http_error(502, "bad gw"), OK),
    )
    comp = generate(GROQ(), MSGS)
    assert comp.retries == 3 and sleeps[0] == 2.5 and 2 <= sleeps[1] < 3 and 4 <= sleeps[2] < 5


def test_retries_are_limited_and_auth_errors_are_not_retried(net, sleeps):
    net.on("/chat/completions", http_error(503, "busy"))
    with pytest.raises(LLMError, match="503"):
        generate(GROQ(retries=2), MSGS)
    assert len(net.requests) == 3 and len(sleeps) == 2
    net.requests.clear()
    net.routes.clear()
    net.on("/chat/completions", http_error(401, "bad key"))
    with pytest.raises(AuthError):
        generate(GROQ(), MSGS)
    assert len(net.requests) == 1


def test_very_long_waits_are_not_attempted(net, sleeps):
    net.on("/chat/completions", http_error(429, "Please try again in 5m0s."))
    with pytest.raises(RateLimitError):
        generate(GROQ(), MSGS)
    assert sleeps == []


def test_mid_stream_failure_resets_and_retries(net, sleeps):
    import urllib.error

    class Broken(list):
        def __iter__(self):
            yield b'data: {"choices":[{"delta":{"content":"par"}}]}\n'
            raise ConnectionResetError("reset")

    first = lambda req: _Resp(Broken())  # noqa: E731
    good = sse({"choices": [{"delta": {"content": "whole"}}]}, "[DONE]")
    net.on("/chat/completions", seq(first, good))
    got, events = [], []
    comp = generate(GROQ(), MSGS, got.append, events.append)
    assert comp.text == "whole" and got == ["par", "whole"]
    assert "reset" in [e["type"] for e in events]  # the UI is told to clear the partial text
    _ = urllib.error


class _Resp:
    def __init__(self, it):
        self.it = it

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(self.it)


# --- fallback chain ------------------------------------------------------------------------------
def test_falls_back_to_the_next_provider(net, sleeps):
    net.on("api.groq.com", http_error(402, "no credit"))
    net.on("generativelanguage", {"candidates": [{"content": {"parts": [{"text": "PROGRAM G END_PROGRAM"}]}}]})
    events: list[dict] = []
    comp = generate([GROQ(), ProviderConfig("gemini", "AIza-key-0001")], MSGS, on_event=events.append)
    assert comp.provider == "gemini" and comp.failed[0]["provider"] == "groq" and comp.failed[0]["kind"] == "quota"
    fb = next(e for e in events if e["type"] == "fallback")
    assert (fb["from"], fb["to"]) == ("groq", "gemini")


def test_primary_rate_limit_switches_fast_instead_of_waiting_long(net, sleeps):
    net.on("api.groq.com", http_error(429, "Please try again in 40s."))  # > 15 s cap when a backup exists
    net.on("api.x.ai", OK)
    comp = generate([GROQ(), ProviderConfig("xai", "xai-key-0001")], MSGS)
    assert comp.provider == "xai" and sleeps == []


def test_all_providers_failing_raises_with_the_history(net, sleeps):
    net.on("api.groq.com", http_error(401, "bad"))
    net.on("api.x.ai", http_error(500, "boom"))
    with pytest.raises(LLMError) as e:
        generate([GROQ(), ProviderConfig("xai", "xai-key-0001", retries=0)], MSGS)
    assert [f["provider"] for f in e.value.failed] == ["groq", "xai"]
    with pytest.raises(ConfigError):
        generate([], MSGS)


# --- model auto-pick -----------------------------------------------------------------------------
def test_pick_model_uses_preferences():
    from plcwright.llm import PROVIDERS

    ms = [ModelInfo("gpt-4o"), ModelInfo("gpt-5-mini"), ModelInfo("gpt-5.1-mini"), ModelInfo("gpt-5")]
    assert pick_model(PROVIDERS["openai"], ms) == "gpt-5.1-mini"  # newest version of the preferred family
    assert pick_model(PROVIDERS["lmstudio"], [ModelInfo("zzz"), ModelInfo("aaa")]) == "zzz"
    assert pick_model(PROVIDERS["groq"], []) == ""


def test_default_model_that_no_longer_exists_is_replaced(net, sleeps):
    gone = http_error(404, {"error": {"message": "The model `gpt-5-mini` does not exist"}})
    net.on("/chat/completions", lambda r: gone if r.json["model"] == "gpt-5-mini" else OK)
    net.on("/models", {"data": [{"id": "gpt-6-mini"}, {"id": "gpt-4o"}]})
    events: list[dict] = []
    comp = generate(ProviderConfig("openai", "sk-test-0001"), MSGS, on_event=events.append)
    assert comp.model == "gpt-6-mini" or net.requests[-1].json["model"] == "gpt-4o"
    assert any(e["type"] == "model" and e["from"] == "gpt-5-mini" for e in events)


def test_explicit_model_that_does_not_exist_is_an_error(net):
    net.on("/chat/completions", http_error(404, {"error": {"message": "model 'nope' not found"}}))
    with pytest.raises(ModelNotFoundError):
        generate(ProviderConfig("openai", "sk-test-0001", "nope"), MSGS)
    assert len(net.requests) == 1  # no guessing when the user chose the model


def test_empty_model_is_picked_from_the_live_list(net):
    net.on("/models", {"data": [{"id": "my-local-model"}]})
    net.on("/chat/completions", OK)
    comp = generate(ProviderConfig("lmstudio"), MSGS)
    assert net.requests[-1].json["model"] == "my-local-model" and comp.text


# --- connection test ------------------------------------------------------------------------------
def test_connection_ok_lists_models(net):
    net.on("/models", {"data": [{"id": "openai/gpt-oss-120b"}, {"id": "qwen/qwen3-32b"}]})
    r = check_connection(GROQ())
    assert r["ok"] and r["models"] == ["openai/gpt-oss-120b", "qwen/qwen3-32b"] and r["model_found"] is True
    r = check_connection(GROQ(model="gone-model"))
    assert r["ok"] and r["model_found"] is False and "try 'openai/gpt-oss-120b'" in r["message"]


def test_connection_failures_are_reported_not_raised(net):
    net.on("/models", http_error(401, "bad key"))
    r = check_connection(GROQ())
    assert not r["ok"] and r["kind"] == "auth" and "rejected" in r["message"]
    assert check_connection(ProviderConfig("groq"))["kind"] == "config"
    assert check_connection(ProviderConfig("offline"))["ok"]


def test_connection_falls_back_to_a_tiny_chat_without_model_list(net):
    net.on("/models", http_error(404, "not found"))
    net.on("/chat/completions", OK)
    r = check_connection(ProviderConfig("compatible", "", "m", "http://x/v1"))
    assert (
        r["ok"]
        and net.requests[-1].json[
            "max_completion_tokens" if "max_completion_tokens" in net.requests[-1].json else "max_tokens"
        ]
        == 256
    )


# --- env config -----------------------------------------------------------------------------------
def test_config_from_env_for_each_provider(monkeypatch):
    for var, val, pid in [
        ("OPENAI_API_KEY", "a", "openai"),
        ("ANTHROPIC_API_KEY", "b", "anthropic"),
        ("GEMINI_API_KEY", "c", "gemini"),
        ("GOOGLE_API_KEY", "d", "gemini"),
        ("GROQ_API_KEY", "e", "groq"),
        ("XAI_API_KEY", "f", "xai"),
        ("MISTRAL_API_KEY", "g", "mistral"),
        ("DEEPSEEK_API_KEY", "h", "deepseek"),
        ("OPENROUTER_API_KEY", "i", "openrouter"),
        ("TOGETHER_API_KEY", "j", "together"),
        ("AZURE_OPENAI_API_KEY", "k", "azure"),
    ]:
        monkeypatch.setenv(var, val)
        assert config_from_env(pid).api_key == val
        monkeypatch.delenv(var)
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://r.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "dep")
    monkeypatch.setenv("AZURE_OPENAI_API_VERSION", "2025-04-01-preview")
    c = config_from_env("azure")
    assert (c.base_url, c.model, c.api_version) == ("https://r.openai.azure.com", "dep", "2025-04-01-preview")
    monkeypatch.setenv("LMSTUDIO_BASE_URL", "http://127.0.0.1:5555/v1")
    assert config_from_env("lmstudio").base_url == "http://127.0.0.1:5555/v1"
    monkeypatch.setenv("OLLAMA_HOST", "myhost:11434")
    assert config_from_env().provider == "ollama" and config_from_env("ollama").base_url == "http://myhost:11434"
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "http://v:8000/v1")
    monkeypatch.setenv("OPENAI_COMPAT_MODEL", "llama")
    assert config_from_env("compatible").model == "llama"


def test_provider_auto_selection_and_settings(monkeypatch):
    assert config_from_env().provider == "offline"
    monkeypatch.setenv("OPENAI_API_KEY", "a")
    monkeypatch.setenv("GROQ_API_KEY", "b")
    assert config_from_env().provider == "groq"  # free-tier providers come first
    monkeypatch.setenv("PLCWRIGHT_PROVIDER", "openai")
    monkeypatch.setenv("PLCWRIGHT_MODEL", "gpt-4.1")
    monkeypatch.setenv("PLCWRIGHT_TEMPERATURE", "0.7")
    monkeypatch.setenv("PLCWRIGHT_MAX_TOKENS", "1234")
    monkeypatch.setenv("PLCWRIGHT_TIMEOUT", "33")
    monkeypatch.setenv("PLCWRIGHT_REASONING_EFFORT", "HIGH")
    c = config_from_env()
    assert (c.provider, c.model, c.temperature, c.max_tokens, c.timeout, c.reasoning_effort) == (
        "openai",
        "gpt-4.1",
        0.7,
        1234,
        33.0,
        "high",
    )
    monkeypatch.setenv("PLCWRIGHT_TEMPERATURE", "hot")
    with pytest.raises(ConfigError):
        config_from_env()
    with pytest.raises(ConfigError, match="unknown provider"):
        config_from_env("nope")


def test_parse_fallbacks(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    chain = parse_fallbacks("groq:openai/gpt-oss-20b, gemini ,", ProviderConfig("openai", "k", temperature=0.5))
    assert [(c.provider, c.model, c.temperature) for c in chain] == [
        ("groq", "openai/gpt-oss-20b", 0.5),
        ("gemini", "gemini-flash-latest", 0.5),
    ]
    assert parse_fallbacks("") == []


def test_config_validation():
    with pytest.raises(ConfigError):
        ProviderConfig("groq", "k", temperature=3)
    with pytest.raises(ConfigError):
        ProviderConfig("groq", "k", max_tokens=1)
    with pytest.raises(ConfigError):
        ProviderConfig("groq", "k", timeout=0)
    cfg = ProviderConfig("groq", "gsk-secret-value")
    assert "gsk-secret-value" not in repr(cfg) and cfg.public()["has_key"] is True
    assert "gsk-secret-value" not in json.dumps(cfg.public())
    assert ProviderConfig("openai", "k").timeout == 300 and ProviderConfig("ollama").timeout == 600


# --- pricing ---------------------------------------------------------------------------------------
def test_cost_estimates(monkeypatch):
    u = Usage(1_000_000, 100_000)
    assert estimate_cost("openai", "gpt-5-mini", u) == pytest.approx(0.25 + 0.2)
    assert estimate_cost("openai", "gpt-5", u) == pytest.approx(1.25 + 1.0)
    assert estimate_cost("anthropic", "claude-sonnet-4-5", u) == pytest.approx(3.0 + 1.5)
    assert estimate_cost("ollama", "anything", u) == 0.0
    assert estimate_cost("openai", "brand-new-model", u) is None
    assert estimate_cost("openrouter", "x/y", Usage(1, 1, reported_cost=0.5)) == 0.5
    assert price_for("groq", "openai/gpt-oss-120b") == (0.15, 0.75)


def test_custom_price_file(tmp_path, monkeypatch):
    f = tmp_path / "p.json"
    f.write_text(
        json.dumps({"models": [{"provider": "*", "match": "special", "input": 10, "output": 20}], "per_tokens": 1000})
    )
    monkeypatch.setenv("PLCWRIGHT_PRICING_FILE", str(f))
    assert estimate_cost("openai", "special-1", Usage(100, 100)) == pytest.approx(3.0)
    monkeypatch.setenv("PLCWRIGHT_PRICING_FILE", str(tmp_path / "missing.json"))
    assert estimate_cost("openai", "gpt-5", Usage(1, 1)) is None


def test_usage_adds_up():
    a = Usage(1, 2, 1)
    a.add(Usage(3, 4, 2, 0.1))
    a.add(Usage(0, 0, 0, 0.2))
    assert (a.input_tokens, a.output_tokens, a.reasoning_tokens, a.total_tokens) == (4, 6, 3, 10)
    assert a.reported_cost == pytest.approx(0.3)


# --- code extraction ---------------------------------------------------------------------------------
PROG = "PROGRAM P\nVAR_INPUT A : BOOL; END_VAR\nEND_PROGRAM"


@pytest.mark.parametrize(
    "reply",
    [
        f"Sure!\n```iecst\n{PROG}\n```\n- note",
        f"```st\n{PROG}\n```",
        f"```\n{PROG}\n```",
        f"<think>maybe PROGRAM X\nEND_PROGRAM</think>\n```iecst\n{PROG}\n```",
        f"```iecst\n{PROG}",  # the closing fence never came
        f"text only {PROG} more text",
        f"```iecst\n{PROG};\n```",  # stray semicolon after END_PROGRAM
        f"```ST\r\n{PROG}\r\n```",
    ],
)
def test_extract_code_variants(reply):
    out = extract_code(reply)
    assert out.startswith("PROGRAM P") and out.endswith("END_PROGRAM\n") and "think" not in out


def test_extract_code_failures():
    with pytest.raises(InvalidResponseError, match="cut off"):
        extract_code("```iecst\nPROGRAM P\nVAR x : BOOL; END_VAR\nx := TRUE;")
    with pytest.raises(InvalidResponseError, match="did not contain"):
        extract_code("I cannot help with that.")
    with pytest.raises(InvalidResponseError):
        extract_code("")
