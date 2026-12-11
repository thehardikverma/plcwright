"""Every provider, with a fake network (no real calls)."""

import json

import pytest

from fakes import http_error, seq, sse
from plcwright.llm import (
    PROVIDERS,
    AuthError,
    BadRequestError,
    ConfigError,
    InvalidResponseError,
    LLMError,
    ModelNotFoundError,
    NetworkError,
    ProviderConfig,
    QuotaError,
    RateLimitError,
    ServerError,
    TimeoutFailure,
    generate,
    list_models,
    redact,
)
from plcwright.llm.providers import adapter_for

MSGS = [
    {"role": "system", "content": "SYS"},
    {"role": "user", "content": "hello"},
]
OK_CHAT = {
    "choices": [{"message": {"content": "```iecst\nPROGRAM A\nEND_PROGRAM\n```"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 11, "completion_tokens": 7, "completion_tokens_details": {"reasoning_tokens": 3}},
}


def test_registry_has_every_provider_with_docs():
    expected = {
        "offline",
        "openai",
        "anthropic",
        "gemini",
        "groq",
        "xai",
        "mistral",
        "deepseek",
        "openrouter",
        "together",
        "azure",
        "ollama",
        "lmstudio",
        "compatible",
    }
    assert set(PROVIDERS) == expected
    assert list(PROVIDERS)[:3] == ["offline", "gemini", "groq"]  # free options first
    for p in PROVIDERS.values():
        d = p.to_dict()
        assert d["title"] and d["help"]
        if p.id != "offline" and p.needs_key:
            assert p.signup_url.startswith("https://") and p.key_env and p.free_tier


# --- OpenAI-protocol providers --------------------------------------------------------------
OPENAI_STYLE = ["openai", "groq", "xai", "mistral", "deepseek", "openrouter", "together", "lmstudio", "compatible"]


@pytest.mark.parametrize("pid", OPENAI_STYLE)
def test_openai_style_request_and_response(net, pid):
    net.on("/chat/completions", OK_CHAT)
    info = PROVIDERS[pid]
    cfg = ProviderConfig(pid, "k-123", "some-model", info.default_base_url or "http://localhost:8000/v1")
    comp = generate(cfg, MSGS)
    r = net.last
    assert r.url == f"{cfg.base_url}/chat/completions"
    assert r.headers["authorization"] == "Bearer k-123"
    assert r.json["model"] == "some-model" and r.json["messages"][0]["role"] == "system"
    assert comp.text.startswith("```iecst") and comp.provider == pid
    assert (comp.usage.input_tokens, comp.usage.output_tokens, comp.usage.reasoning_tokens) == (11, 7, 3)


def test_openrouter_sends_headers_and_reports_cost(net):
    net.on("/chat/completions", {**OK_CHAT, "usage": {"prompt_tokens": 5, "completion_tokens": 5, "cost": 0.0123}})
    comp = generate(ProviderConfig("openrouter", "k", "x/y"), MSGS)
    assert net.last.headers["x-title"] == "PLCwright" and net.last.json["usage"] == {"include": True}
    assert comp.usage.reported_cost == 0.0123


def test_key_optional_for_local_servers(net):
    net.on("/chat/completions", OK_CHAT)
    generate(ProviderConfig("lmstudio", "", "local-model"), MSGS)
    assert "authorization" not in net.last.headers
    assert net.last.url == "http://localhost:1234/v1/chat/completions"
    with pytest.raises(ConfigError, match="base URL"):
        generate(ProviderConfig("compatible", "", "m"), MSGS)


def test_missing_key_or_model_is_a_config_error():
    with pytest.raises(ConfigError, match="API key"):
        generate(ProviderConfig("groq", "", "m"), MSGS)
    with pytest.raises(ConfigError, match="offline"):
        generate(ProviderConfig("offline"), MSGS)


@pytest.mark.parametrize("model", ["gpt-5", "gpt-5-mini", "o3", "o4-mini", "o1"])
def test_openai_reasoning_models_use_their_own_parameters(net, model):
    net.on("/chat/completions", OK_CHAT)
    generate(ProviderConfig("openai", "k", model, reasoning_effort="low", max_tokens=5000, temperature=0.7), MSGS)
    p = net.last.json
    assert "temperature" not in p and "max_tokens" not in p
    assert p["max_completion_tokens"] == 5000 and p["reasoning_effort"] == "low"
    assert p["messages"][0]["role"] == "developer"


def test_openai_chat_models_keep_temperature(net):
    net.on("/chat/completions", OK_CHAT)
    generate(ProviderConfig("openai", "k", "gpt-4.1", temperature=0.3, reasoning_effort="high"), MSGS)
    p = net.last.json
    assert p["temperature"] == 0.3 and "reasoning_effort" not in p and p["messages"][0]["role"] == "system"
    assert p["max_completion_tokens"] == 4096
    generate(ProviderConfig("openai", "k", "gpt-5-chat-latest"), MSGS)
    assert "temperature" in net.last.json


def test_groq_gpt_oss_accepts_reasoning_effort(net):
    net.on("/chat/completions", OK_CHAT)
    generate(ProviderConfig("groq", "k", reasoning_effort="low"), MSGS)
    assert net.last.json["reasoning_effort"] == "low" and net.last.json["model"] == "openai/gpt-oss-120b"
    assert net.last.json["temperature"] == 0.2


def test_unsupported_parameters_are_dropped_and_retried(net):
    err = http_error(
        400, {"error": {"message": "Unsupported value: 'temperature' does not support 0.2 with this model."}}
    )
    net.on("/chat/completions", seq(err, OK_CHAT))
    comp = generate(ProviderConfig("compatible", "k", "weird", "http://x/v1"), MSGS)
    assert comp.text and "temperature" in net.requests[0].json and "temperature" not in net.requests[1].json


def test_max_tokens_parameter_is_swapped_when_rejected(net):
    err = http_error(400, {"error": {"message": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens'."}})
    net.on("/chat/completions", seq(err, OK_CHAT))
    generate(ProviderConfig("mistral", "k", "m"), MSGS)
    assert "max_tokens" in net.requests[0].json and "max_completion_tokens" in net.requests[1].json


def test_stream_options_dropped_for_servers_that_reject_them(net):
    err = http_error(400, "unknown field stream_options")
    net.on("/chat/completions", seq(err, sse({"choices": [{"delta": {"content": "hi"}}]}, "[DONE]")))
    got = []
    generate(ProviderConfig("lmstudio", "", "m"), MSGS, got.append)
    assert got == ["hi"] and "stream_options" not in net.requests[1].json


def test_openai_streaming_with_usage(net):
    net.on(
        "/chat/completions",
        sse(
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "PROGRAM "}}]},
            {"choices": [{"delta": {"content": "A END_PROGRAM"}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}},
            "[DONE]",
        ),
    )
    got: list[str] = []
    comp = generate(ProviderConfig("xai", "k", "grok-4"), MSGS, got.append)
    assert got == ["PROGRAM ", "A END_PROGRAM"] and comp.text == "PROGRAM A END_PROGRAM"
    assert net.last.json["stream"] is True and net.last.json["stream_options"] == {"include_usage": True}
    assert (comp.usage.input_tokens, comp.usage.output_tokens, comp.finish_reason) == (9, 4, "stop")


def test_mistral_style_chunk_content(net):
    net.on(
        "/chat/completions",
        {"choices": [{"message": {"content": [{"type": "text", "text": "ab"}, {"type": "text", "text": "c"}]}}]},
    )
    assert generate(ProviderConfig("mistral", "k"), MSGS).text == "abc"


def test_empty_reply_and_token_budget_errors(net):
    net.on("/chat/completions", {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]})
    with pytest.raises(InvalidResponseError, match="token budget"):
        generate(ProviderConfig("openai", "k", "gpt-5"), MSGS)
    net.routes.clear()
    net.on("/chat/completions", {"nope": 1})
    with pytest.raises(InvalidResponseError, match="unexpected"):
        generate(ProviderConfig("groq", "k"), MSGS)


def test_stream_error_event(net):
    net.on("/chat/completions", sse({"error": {"message": "boom sk-abcdefghijklmnopqrstu"}}))
    with pytest.raises(LLMError) as e:
        generate(ProviderConfig("groq", "k"), MSGS, lambda t: None)
    assert "sk-abcdefghijklmnopqrstu" not in str(e.value)


# --- Anthropic ---------------------------------------------------------------------------------
def test_anthropic_request_shape(net):
    net.on(
        "/messages",
        {
            "content": [{"type": "text", "text": "PROGRAM A END_PROGRAM"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 20, "output_tokens": 8},
        },
    )
    msgs = [
        *MSGS,
        {"role": "assistant", "content": "code"},
        {"role": "user", "content": "fix"},
        {"role": "user", "content": "more"},
    ]
    comp = generate(ProviderConfig("anthropic", "ant-key", temperature=0.1, max_tokens=999), msgs)
    r = net.last
    assert r.url == "https://api.anthropic.com/v1/messages"
    assert r.headers["x-api-key"] == "ant-key" and r.headers["anthropic-version"] == "2023-06-01"
    assert r.json["system"] == "SYS" and r.json["max_tokens"] == 999 and r.json["temperature"] == 0.1
    assert [m["role"] for m in r.json["messages"]] == ["user", "assistant", "user"]
    assert r.json["messages"][2]["content"] == "fix\n\nmore"  # consecutive turns are merged
    assert comp.usage.input_tokens == 20 and comp.usage.output_tokens == 8 and comp.model == "claude-sonnet-4-5"


def test_anthropic_streaming(net):
    net.on(
        "/messages",
        sse(
            {"type": "message_start", "message": {"usage": {"input_tokens": 30, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "PROGRAM "}},
            {"type": "ping"},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "X END_PROGRAM"}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 12}},
            {"type": "message_stop"},
        ),
    )
    got: list[str] = []
    comp = generate(ProviderConfig("anthropic", "k"), MSGS, got.append)
    assert "".join(got) == comp.text == "PROGRAM X END_PROGRAM"
    assert (comp.usage.input_tokens, comp.usage.output_tokens, comp.finish_reason) == (30, 12, "end_turn")
    assert net.last.json["stream"] is True


def test_anthropic_stream_error_and_temperature_drop(net):
    net.on("/messages", sse({"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}))
    with pytest.raises(LLMError, match="Overloaded"):
        generate(ProviderConfig("anthropic", "k"), MSGS, lambda t: None)
    net.routes.clear()
    err = http_error(
        400, {"error": {"type": "invalid_request_error", "message": "`temperature` is deprecated for this model."}}
    )
    net.on("/messages", seq(err, {"content": [{"type": "text", "text": "ok"}], "usage": {}}))
    generate(ProviderConfig("anthropic", "k"), MSGS)
    assert "temperature" not in net.last.json


def test_anthropic_models(net):
    net.on(
        "/models",
        {"data": [{"id": "claude-sonnet-4-5", "display_name": "Claude Sonnet 4.5"}, {"id": "claude-haiku-4-5"}]},
    )
    ms = list_models(ProviderConfig("anthropic", "k"))
    assert [m.id for m in ms] == ["claude-sonnet-4-5", "claude-haiku-4-5"] and ms[0].name == "Claude Sonnet 4.5"
    assert net.last.headers["x-api-key"] == "k"
    with pytest.raises(ConfigError):
        list_models(ProviderConfig("anthropic"))


# --- Gemini ------------------------------------------------------------------------------------
GEMINI_OK = {
    "candidates": [
        {
            "content": {"parts": [{"text": "hidden thoughts", "thought": True}, {"text": "PROGRAM G END_PROGRAM"}]},
            "finishReason": "STOP",
        }
    ],
    "usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 10, "thoughtsTokenCount": 25},
}


def test_gemini_key_in_header_not_url(net):
    net.on(":generateContent", GEMINI_OK)
    comp = generate(
        ProviderConfig("gemini", "AIzaKEY-0123456789abcdef0123456789abcd", "models/gemini-2.5-pro", max_tokens=777),
        MSGS,
    )
    r = net.last
    assert "AIza" not in r.url and r.url.endswith("/models/gemini-2.5-pro:generateContent")
    assert r.headers["x-goog-api-key"].startswith("AIza")
    assert (
        r.json["systemInstruction"]["parts"][0]["text"] == "SYS"
        and r.json["generationConfig"]["maxOutputTokens"] == 777
    )
    assert comp.text == "PROGRAM G END_PROGRAM"  # thought parts are not part of the answer
    assert (comp.usage.input_tokens, comp.usage.output_tokens, comp.usage.reasoning_tokens) == (40, 35, 25)


def test_gemini_streaming_and_blocked_reply(net):
    net.on(
        ":streamGenerateContent",
        sse(
            {"candidates": [{"content": {"parts": [{"text": "PROGRAM "}]}}]},
            {
                "candidates": [{"content": {"parts": [{"text": "Q END_PROGRAM"}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 4},
            },
        ),
    )
    got: list[str] = []
    comp = generate(ProviderConfig("gemini", "k"), MSGS, got.append)
    assert got == ["PROGRAM ", "Q END_PROGRAM"] and comp.usage.output_tokens == 4
    assert "alt=sse" in net.last.url
    net.routes.clear()
    net.on(
        ":generateContent", {"candidates": [{"finishReason": "SAFETY"}], "promptFeedback": {"blockReason": "SAFETY"}}
    )
    with pytest.raises(InvalidResponseError, match="no text"):
        generate(ProviderConfig("gemini", "k"), MSGS)


def test_gemini_models_filtered_to_chat_capable(net):
    net.on(
        "/models",
        {
            "models": [
                {
                    "name": "models/gemini-2.5-flash",
                    "displayName": "Gemini 2.5 Flash",
                    "supportedGenerationMethods": ["generateContent"],
                    "inputTokenLimit": 1048576,
                },
                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
            ]
        },
    )
    ms = list_models(ProviderConfig("gemini", "k"))
    assert [m.id for m in ms] == ["gemini-2.5-flash"] and ms[0].context == 1048576


# --- Azure -------------------------------------------------------------------------------------
def test_azure_url_header_and_payload(net):
    net.on("/chat/completions", OK_CHAT)
    cfg = ProviderConfig(
        "azure", "az-key", "my-deployment", "https://res.openai.azure.com/", api_version="2025-04-01-preview"
    )
    generate(cfg, MSGS)
    r = net.last
    assert (
        r.url
        == "https://res.openai.azure.com/openai/deployments/my-deployment/chat/completions?api-version=2025-04-01-preview"
    )
    assert r.headers["api-key"] == "az-key" and "authorization" not in r.headers
    assert "model" not in r.json and "max_completion_tokens" in r.json
    generate(ProviderConfig("azure", "k", "gpt-5-mini", "https://r.openai.azure.com"), MSGS)
    assert "temperature" not in net.last.json and net.last.json["messages"][0]["role"] == "developer"
    assert "api-version=2024-10-21" in net.last.url


def test_azure_requires_endpoint_deployment_key():
    for cfg, word in (
        (ProviderConfig("azure", "k", "d"), "endpoint"),
        (ProviderConfig("azure", "k", "", "https://x"), "deployment"),
        (ProviderConfig("azure", "", "d", "https://x"), "API key"),
    ):
        with pytest.raises(ConfigError, match=word):
            generate(cfg, MSGS)


def test_azure_lists_deployments(net):
    net.on("/openai/deployments", {"data": [{"id": "prod-gpt", "model": "gpt-4.1"}, {"id": "dev"}]})
    ms = list_models(ProviderConfig("azure", "k", "", "https://r.openai.azure.com"))
    assert [m.id for m in ms] == ["dev", "prod-gpt"]
    assert "api-version=" in net.last.url


# --- Ollama ------------------------------------------------------------------------------------
def test_ollama_streams_ndjson(net):
    lines = [
        json.dumps({"message": {"content": "PROGRAM "}, "done": False}),
        json.dumps({"message": {"content": "O END_PROGRAM"}, "done": False}),
        json.dumps(
            {"message": {"content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 50, "eval_count": 9}
        ),
    ]
    net.on("/api/chat", lines)
    got: list[str] = []
    comp = generate(ProviderConfig("ollama"), MSGS, got.append)
    assert "".join(got) == "PROGRAM O END_PROGRAM" and comp.usage.input_tokens == 50 and comp.usage.output_tokens == 9
    assert net.last.url == "http://localhost:11434/api/chat" and net.last.json["options"]["num_predict"] == 4096
    assert "authorization" not in net.last.headers


def test_ollama_errors_and_models(net):
    net.on("/api/chat", [json.dumps({"error": "model 'zzz' not found"})])
    with pytest.raises(ModelNotFoundError, match="ollama pull zzz"):
        generate(ProviderConfig("ollama", model="zzz"), MSGS)
    net.routes.clear()
    net.on("/api/tags", {"models": [{"name": "qwen2.5-coder:7b"}, {"name": "llama3.2:3b"}]})
    assert [m.id for m in list_models(ProviderConfig("ollama"))] == ["llama3.2:3b", "qwen2.5-coder:7b"]


def test_ollama_not_running_message(net):
    import urllib.error

    net.on("/api/chat", urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")))
    with pytest.raises(NetworkError, match="ollama serve"):
        generate(ProviderConfig("ollama", retries=0), MSGS, lambda t: None)


# --- model lists for OpenAI-style providers ---------------------------------------------------------
def test_model_lists_hide_non_chat_models(net):
    net.on(
        "/models",
        {
            "data": [
                {"id": "gpt-5", "context_window": 400000},
                {"id": "text-embedding-3-small"},
                {"id": "whisper-1"},
                {"id": "gpt-4o-mini-tts"},
                {"id": "openai/gpt-oss-120b", "context_window": 131072},
            ]
        },
    )
    ids = [m.id for m in list_models(ProviderConfig("openai", "k"))]
    assert ids == ["gpt-5", "openai/gpt-oss-120b"]
    assert net.last.headers["authorization"] == "Bearer k"
    with pytest.raises(ConfigError):
        list_models(ProviderConfig("openai"))
    assert list_models(ProviderConfig("offline")) == []


def test_adapter_for_offline_fails():
    with pytest.raises(ConfigError):
        adapter_for(PROVIDERS["offline"])


# --- error classification and redaction ----------------------------------------------------------------
@pytest.mark.parametrize(
    "status,body,exc,word",
    [
        (
            401,
            {"error": {"message": "Incorrect API key provided: sk-abcdefghijklmnopqrstuvwx"}},
            AuthError,
            "key was rejected",
        ),
        (403, {"error": {"message": "forbidden"}}, AuthError, "denied"),
        (402, {"error": {"message": "Payment required"}}, QuotaError, "no credit"),
        (
            429,
            {"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}},
            QuotaError,
            "credit",
        ),
        (429, {"error": {"message": "Rate limit reached. Please try again in 2s."}}, RateLimitError, "rate limit"),
        (404, {"error": {"message": "The model `gpt-9` does not exist"}}, ModelNotFoundError, "model not found"),
        (400, {"error": {"message": "model_not_found"}}, ModelNotFoundError, "model"),
        (404, "page not found", BadRequestError, "base URL"),
        (400, {"error": {"message": "prompt too long"}}, BadRequestError, "prompt too long"),
        (500, "oops", ServerError, "HTTP 500"),
        (503, "busy", ServerError, "HTTP 503"),
        (408, "slow", TimeoutFailure, "timed out"),
    ],
)
def test_http_errors_are_classified(net, status, body, exc, word):
    net.on("/chat/completions", http_error(status, body))
    with pytest.raises(exc, match=word) as e:
        generate(ProviderConfig("compatible", "sk-abcdefghijklmnopqrstuvwx", "m", "http://x/v1", retries=0), MSGS)
    assert "sk-abcdefghijklmnopqrstuvwx" not in str(e.value)


def test_network_errors(net):
    import urllib.error

    net.on("/chat/completions", urllib.error.URLError(TimeoutError("timed out")))
    with pytest.raises(TimeoutFailure, match="no answer"):
        generate(ProviderConfig("groq", "k", retries=0), MSGS)
    net.routes.clear()
    net.on("/chat/completions", urllib.error.URLError(ConnectionRefusedError("refused")))
    with pytest.raises(NetworkError, match="cannot reach"):
        generate(ProviderConfig("groq", "k", retries=0), MSGS)
    net.routes.clear()
    net.on("/chat/completions", b"<html>not json</html>")
    with pytest.raises(InvalidResponseError, match="JSON"):
        generate(ProviderConfig("groq", "k"), MSGS)
    with pytest.raises(BadRequestError, match="http"):
        generate(ProviderConfig("compatible", "k", "m", "ftp://x"), MSGS)


def test_redact_patterns():
    assert redact("key=sk-1234567890abcdefghij1234", "") == "key=***"
    assert redact("my secret abcd", "abcd") == "my secret ***"
    assert "gsk_" not in redact("failed with gsk_abcdefghijklmnopqrstuvwxyz", "")
    assert "AIza" not in redact("url AIzaSyA-abcdefghijklmnopqrstuvwxyz012345", "")
    assert redact("normal text without secrets", "") == "normal text without secrets"


def test_request_too_large_429_is_not_retried_as_a_rate_limit():
    from plcwright.llm.errors import BadRequestError
    from plcwright.llm.http import classify_http_error

    body = (
        '{"error":{"message":"Request too large for model `qwen/qwen3.8-27b` on output tokens per minute '
        '(OTPM): Limit 1000, Requested 1040.","type":"tokens","code":"rate_limit_exceeded"}}'
    )
    err = classify_http_error(429, body, {}, "Groq", "")
    assert isinstance(err, BadRequestError) and not err.retryable
    assert "Lower max tokens" in str(err)
    assert isinstance(
        classify_http_error(429, '{"error":{"message":"Rate limit reached"}}', {}, "Groq", ""), RateLimitError
    )
