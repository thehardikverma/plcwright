import http.client
import json
import threading

import pytest

from plcwright.cli import main
from plcwright.examples import get_example
from plcwright.web.server import make_server


def test_cli_run_offline(capsys):
    code = main(
        ["run", "start", "the", "conveyor", "and", "pause", "2", "seconds", "for", "each", "box", "--no-matiec"]
    )
    out = capsys.readouterr().out
    assert code == 0 and "VERDICT: PASS" in out and "builtin" in out


def test_cli_run_json_and_output(tmp_path, capsys):
    f = tmp_path / "p.st"
    assert main(["run", "tank level", "--json", "-o", str(f)]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["station"]["id"] == "tank" and f.read_text().startswith("(*")


def test_cli_check_unsafe(tmp_path, capsys):
    f = tmp_path / "u.st"
    f.write_text(get_example("unsafe_conveyor").code)
    assert main(["check", str(f), "--timeline", "--no-code"]) == 1
    out = capsys.readouterr().out
    assert "SAF002" in out and "FAIL" in out and "operator presses" in out


def test_cli_misc(capsys, tmp_path):
    assert main(["examples"]) == 0 and "conveyor_sorting" in capsys.readouterr().out
    assert main(["examples", "--show", "star_delta"]) == 0 and "PROGRAM StarDelta" in capsys.readouterr().out
    assert main(["examples", "--show", "nope"]) == 2
    assert main(["stations"]) == 0 and "tank" in capsys.readouterr().out
    assert main(["stations", "--io", "traffic"]) == 0 and "PED_GREEN" in capsys.readouterr().out
    assert main(["stations", "--io", "nope"]) == 2
    assert main(["check", str(tmp_path / "missing.st")]) == 2
    assert main(["doctor"]) == 0 and "matiec" in capsys.readouterr().out
    assert main(["run", "x", "--station", "nope"]) == 2
    with pytest.raises(SystemExit):
        main(["--version"])


@pytest.fixture(scope="module")
def server():
    httpd = make_server("127.0.0.1", 0, rate_limit=0)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield httpd.server_port
    httpd.shutdown()
    httpd.server_close()


def req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    h = {"Host": f"127.0.0.1:{port}"}
    if body is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = c.getresponse()
    data = r.read()
    return r.status, (json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data), r


def test_web_static_and_meta(server):
    s, body, r = req(server, "GET", "/")
    assert s == 200 and b"PLCwright" in body and "frame-ancestors" in r.getheader("Content-Security-Policy")
    for p in ("/static/app.js", "/static/style.css", "/static/favicon.svg"):
        assert req(server, "GET", p)[0] == 200
    s, meta, _ = req(server, "GET", "/api/meta")
    assert s == 200 and len(meta["stations"]) == 4 and any(p["id"] == "ollama" for p in meta["providers"])
    assert {"openai", "anthropic", "azure", "lmstudio", "compatible"} <= {p["id"] for p in meta["providers"]}
    assert all(isinstance(p["env_key"], bool) for p in meta["providers"])
    assert "approximate" in meta["pricing_note"] and meta["version"] == "0.2.0"
    assert req(server, "GET", "/api/example?id=tank_level")[1]["code"].startswith("(*")
    assert req(server, "GET", "/api/example?id=nope")[0] == 404
    assert req(server, "GET", "/nope")[0] == 404
    assert req(server, "GET", "/healthz")[1] == {"ok": True}


def test_web_run_and_check(server):
    s, d, _ = req(server, "POST", "/api/run", {"task": "star delta starter", "provider": {"provider": "offline"}})
    assert s == 200 and d["summary"]["verdict"] == "pass" and d["scenarios"][0]["series"]
    s, d, _ = req(server, "POST", "/api/check", {"code": get_example("unsafe_conveyor").code})
    assert s == 200 and d["summary"]["verdict"] == "fail"
    assert req(server, "POST", "/api/run", {"task": ""})[0] == 400
    assert req(server, "POST", "/api/check", {"code": " "})[0] == 400
    assert req(server, "POST", "/api/run", {"task": "x" * 5000})[0] == 400
    assert req(server, "POST", "/api/nope", {})[0] == 404


def test_web_security(server, capfd, net):
    import urllib.error

    net.on("llm.example.test:9", urllib.error.URLError(ConnectionRefusedError("refused")))
    assert req(server, "GET", "/api/meta", headers={"Host": "evil.example"})[0] == 403
    c = http.client.HTTPConnection("127.0.0.1", server)
    c.request("POST", "/api/run", body="{}", headers={"Content-Type": "text/plain"})
    assert c.getresponse().status == 415
    c = http.client.HTTPConnection("127.0.0.1", server)
    c.request("POST", "/api/run", body="not json", headers={"Content-Type": "application/json"})
    assert c.getresponse().status == 400
    # a key is used for the request, never echoed back or logged
    s, d, _ = req(
        server,
        "POST",
        "/api/run",
        {
            "task": "motor",
            "provider": {
                "provider": "compatible",
                "api_key": "sk-TOPSECRET-123",
                "model": "m",
                "base_url": "http://llm.example.test:9/v1",
            },
            "repairs": 0,
        },
    )
    assert s == 200 and d["error"] and "sk-TOPSECRET-123" not in json.dumps(d)  # error text is key-free
    assert d["provider"]["has_key"] is True
    assert req(server, "POST", "/api/run", {"task": "x", "provider": "groq"})[0] == 400
    err = capfd.readouterr().err
    assert "sk-TOPSECRET-123" not in err and "POST /api/run" in err


def test_provider_from_request_validates_shape(monkeypatch):
    from plcwright.llm import ConfigError
    from plcwright.web.server import fallbacks_from_request, provider_from_request

    with pytest.raises(ValueError):
        provider_from_request("groq")
    with pytest.raises(ValueError):
        provider_from_request({"provider": "groq", "api_key": 123})
    with pytest.raises(ConfigError):
        provider_from_request({"provider": "nope"})
    with pytest.raises(ValueError, match="number"):
        provider_from_request({"provider": "groq", "temperature": "hot"})
    cfg = provider_from_request(
        {"provider": "groq", "api_key": " gsk_TESTKEY ", "model": "m", "max_tokens": "500", "temperature": 0.9}
    )
    assert (
        cfg.api_key == "gsk_TESTKEY" and "TESTKEY" not in repr(cfg) and cfg.max_tokens == 500 and cfg.temperature == 0.9
    )
    assert provider_from_request({"provider": "groq"}).temperature == 0.2
    monkeypatch.setenv("GROQ_API_KEY", "gsk_ENVKEY_0000")
    assert provider_from_request({"provider": "groq"}).api_key == "gsk_ENVKEY_0000"  # server-side env fallback
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://r.openai.azure.com")
    assert (
        provider_from_request({"provider": "azure", "api_key": "k", "model": "d"}).base_url
        == "https://r.openai.azure.com"
    )
    assert [
        c.provider
        for c in fallbacks_from_request({"fallbacks": [{"provider": "groq", "api_key": "x"}, {"provider": "offline"}]})
    ] == ["groq"]
    with pytest.raises(ValueError):
        fallbacks_from_request({"fallbacks": [{}] * 4})
    with pytest.raises(ValueError):
        fallbacks_from_request({"fallbacks": "groq"})


SECRET = "gsk_SECRET_do_not_leak_0123456789"
OK_REPLY = {
    "choices": [{"message": {"content": "```iecst\n%s\n```"}}],
    "usage": {"prompt_tokens": 30, "completion_tokens": 20},
}


def _program_reply():
    code = get_example("motor_start_stop").code
    return {**OK_REPLY, "choices": [{"message": {"content": f"```iecst\n{code}\n```"}}]}


def test_web_models_and_test_connection(server, net, capfd):
    net.on("api.groq.com/openai/v1/models", {"data": [{"id": "openai/gpt-oss-120b"}, {"id": "whisper-large-v3"}]})
    p = {"provider": "groq", "api_key": SECRET}
    s, d, _ = req(server, "POST", "/api/models", {"provider": p})
    assert (
        s == 200
        and [m["id"] for m in d["models"]] == ["openai/gpt-oss-120b"]
        and d["suggested"] == "openai/gpt-oss-120b"
    )
    s, d, _ = req(server, "POST", "/api/test", {"provider": p})
    assert s == 200 and d["ok"] and d["model_found"] is True
    assert net.last.headers["authorization"] == f"Bearer {SECRET}"
    s, d, _ = req(server, "POST", "/api/models", {"provider": {"provider": "groq"}})
    assert s == 400 and "API key" in d["error"] and d["kind"] == "config"
    assert SECRET not in capfd.readouterr().err


def test_web_run_with_a_provider_and_fallback_never_leaks_keys(server, net, capfd):
    from fakes import http_error

    net.on("api.groq.com", http_error(429, {"error": {"message": f"quota for {SECRET}; Please try again in 90s"}}))
    net.on("api.x.ai", _program_reply())
    body = {
        "task": "motor start stop",
        "station": "conveyor",
        "repairs": 0,
        "provider": {"provider": "groq", "api_key": SECRET},
        "fallbacks": [{"provider": "xai", "api_key": "xai-SECOND-key-0123456789"}],
    }
    s, d, _ = req(server, "POST", "/api/run", body)
    raw = json.dumps(d)
    assert s == 200 and d["summary"]["verdict"] in ("pass", "warn") and d["provider"]["provider"] == "xai"
    assert d["usage"]["calls"] == 1 and d["usage"]["fallbacks"][0]["provider"] == "groq"
    assert SECRET not in raw and "xai-SECOND-key" not in raw
    assert SECRET not in capfd.readouterr().err


def test_web_stream_sends_events_then_result(server, net, capfd):
    from fakes import sse

    code = get_example("motor_start_stop").code
    pieces = [code[i : i + 40] for i in range(0, len(code), 40)]
    events = [{"choices": [{"delta": {"content": "```iecst\n"}}]}]
    events += [{"choices": [{"delta": {"content": t}}]} for t in pieces]
    events += [
        {"choices": [{"delta": {"content": "\n```"}}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 20}},
        "[DONE]",
    ]
    net.on("api.groq.com", sse(*events))
    c = http.client.HTTPConnection("127.0.0.1", server, timeout=60)
    body = {"task": "motor", "station": "conveyor", "repairs": 0, "provider": {"provider": "groq", "api_key": SECRET}}
    c.request(
        "POST", "/api/run/stream", json.dumps(body), {"Content-Type": "application/json", "Host": f"127.0.0.1:{server}"}
    )
    r = c.getresponse()
    assert r.status == 200 and r.getheader("Content-Type").startswith("text/event-stream")
    raw = r.read().decode()
    evs = [json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:")]
    types = [e["type"] for e in evs]
    assert types[0] == "stage" and "token" in types and types[-1] == "result"
    streamed = "".join(e["text"] for e in evs if e["type"] == "token")
    assert "PROGRAM MotorStartStop" in streamed
    assert evs[-1]["result"]["usage"]["output_tokens"] == 20 and SECRET not in raw
    assert SECRET not in capfd.readouterr().err


def test_web_stream_reports_errors_as_events(server, net):
    from fakes import http_error

    net.on("api.groq.com", http_error(401, "bad key"))
    c = http.client.HTTPConnection("127.0.0.1", server, timeout=60)
    body = {"task": "motor", "provider": {"provider": "groq", "api_key": SECRET}, "repairs": 0}
    c.request(
        "POST", "/api/run/stream", json.dumps(body), {"Content-Type": "application/json", "Host": f"127.0.0.1:{server}"}
    )
    evs = [json.loads(x[5:]) for x in c.getresponse().read().decode().splitlines() if x.startswith("data:")]
    assert evs[-1]["type"] == "result" and "rejected" in evs[-1]["result"]["error"]
    # bad requests are rejected before streaming starts
    assert req(server, "POST", "/api/run/stream", {"task": "", "provider": {"provider": "groq"}})[0] == 400
    assert req(server, "POST", "/api/run/stream", {"task": "x", "provider": {"provider": "nope"}})[0] == 400


# --- CLI with providers ------------------------------------------------------------------------------------------
def test_cli_run_with_provider_streams_and_reports_cost(net, monkeypatch, capsys):
    from fakes import sse

    code = get_example("motor_start_stop").code
    net.on(
        "api.groq.com",
        sse(
            {"choices": [{"delta": {"content": f"```iecst\n{code}\n```"}}]},
            {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 500}},
            "[DONE]",
        ),
    )
    monkeypatch.setenv("GROQ_API_KEY", SECRET)
    assert (
        main(
            [
                "run",
                "motor start stop",
                "--provider",
                "groq",
                "--station",
                "conveyor",
                "--repairs",
                "0",
                "--no-code",
                "--stream",
            ]
        )
        == 0
    )
    cap = capsys.readouterr()
    assert "model output (streaming)" in cap.err and "PROGRAM MotorStartStop" in cap.err
    assert "Tokens   : 1000 in / 500 out" in cap.out and "est. cost $0.0005" in cap.out
    assert SECRET not in cap.out + cap.err
    assert net.last.json["stream"] is True


def test_cli_fallback_and_retry_messages(net, monkeypatch, capsys):
    from fakes import http_error, sse

    code = get_example("motor_start_stop").code
    net.on("api.groq.com", http_error(402, "no credit"))
    gem = {"candidates": [{"content": {"parts": [{"text": f"```iecst\n{code}\n```"}]}}]}
    net.on("generativelanguage", lambda r: sse(gem) if "stream" in r.url else gem)
    monkeypatch.setenv("GROQ_API_KEY", SECRET)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-second-0000")
    assert (
        main(
            [
                "run",
                "motor",
                "--provider",
                "groq",
                "--fallback",
                "gemini",
                "--station",
                "conveyor",
                "--repairs",
                "0",
                "--json",
                "--no-stream",
            ]
        )
        == 0
    )
    d = json.loads(capsys.readouterr().out)
    assert d["provider"]["provider"] == "gemini" and d["usage"]["fallbacks"][0]["kind"] == "quota"
    monkeypatch.setenv("PLCWRIGHT_FALLBACK", "gemini")
    assert (
        main(["run", "motor", "--provider", "groq", "--station", "conveyor", "--repairs", "0", "--stream", "--no-code"])
        == 0
    )
    assert "switching to gemini" in capsys.readouterr().err


def test_cli_models_test_and_errors(net, monkeypatch, capsys):
    net.on("/models", {"data": [{"id": "openai/gpt-oss-120b", "context_window": 131072}]})
    monkeypatch.setenv("GROQ_API_KEY", SECRET)
    assert main(["models", "--provider", "groq"]) == 0
    out = capsys.readouterr().out
    assert "openai/gpt-oss-120b  (131072 ctx)" in out and "1 models" in out
    assert main(["test", "--provider", "groq"]) == 0 and capsys.readouterr().out.startswith("OK")
    assert main(["test", "--provider", "groq", "--model", "nope"]) == 0 and "not in the list" in capsys.readouterr().out
    monkeypatch.delenv("GROQ_API_KEY")
    assert main(["models", "--provider", "groq"]) == 2 and "API key" in capsys.readouterr().err
    assert main(["test", "--provider", "groq"]) == 1 and capsys.readouterr().out.startswith("FAIL")
    assert main(["test", "--provider", "groq", "--timeout", "0"]) == 2
    assert main(["run", "x", "--provider", "groq"]) == 2


def test_cli_settings_reach_the_request(net, monkeypatch, capsys):
    code = get_example("motor_start_stop").code
    net.on("/chat/completions", {"choices": [{"message": {"content": f"```iecst\n{code}\n```"}}], "usage": {}})
    assert (
        main(
            [
                "run",
                "motor",
                "--provider",
                "openai",
                "--model",
                "o3",
                "--temperature",
                "0.9",
                "--max-tokens",
                "777",
                "--reasoning-effort",
                "low",
                "--timeout",
                "42",
                "--station",
                "conveyor",
                "--repairs",
                "0",
                "--no-stream",
                "--json",
            ]
        )
        == 2
    )  # no key
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-0000")
    assert (
        main(
            [
                "run",
                "motor",
                "--provider",
                "openai",
                "--model",
                "o3",
                "--temperature",
                "0.9",
                "--max-tokens",
                "777",
                "--reasoning-effort",
                "low",
                "--timeout",
                "42",
                "--station",
                "conveyor",
                "--repairs",
                "0",
                "--no-stream",
                "--json",
            ]
        )
        == 0
    )
    p = net.last.json
    assert p["max_completion_tokens"] == 777 and p["reasoning_effort"] == "low" and "temperature" not in p
    capsys.readouterr()


def test_server_env_key_is_never_sent_to_a_browser_chosen_base_url(monkeypatch):
    """A client must not be able to read the server's API key by pointing the server at its own host."""
    from plcwright.llm import ConfigError
    from plcwright.web.server import provider_from_request

    monkeypatch.setenv("OPENAI_API_KEY", "sk-SERVER-ENV-KEY")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert provider_from_request({"provider": "openai"}).api_key == "sk-SERVER-ENV-KEY"
    with pytest.raises(ConfigError, match="refusing"):
        provider_from_request({"provider": "openai", "base_url": "https://attacker.example/v1"})
    # the client's own key may go to its own endpoint
    cfg = provider_from_request({"provider": "openai", "api_key": "mine", "base_url": "https://my.example/v1"})
    assert cfg.api_key == "mine" and cfg.base_url == "https://my.example/v1"
    # the operator-configured endpoint is trusted
    monkeypatch.setenv("OPENAI_BASE_URL", "https://corp-proxy.example/v1")
    cfg = provider_from_request({"provider": "openai", "base_url": "https://corp-proxy.example/v1/"})
    assert cfg.api_key == "sk-SERVER-ENV-KEY"


def test_web_rejects_badly_typed_fields_with_400_not_500(server):
    for body in (
        {"task": "x", "provider": {"provider": "offline"}, "repairs": [1]},
        {"task": "x", "station": ["conveyor"]},
        {"task": "x", "station": {"a": 1}},
    ):
        assert req(server, "POST", "/api/run", body)[0] == 400
    assert req(server, "POST", "/api/check", {"code": "x", "station": ["a"]})[0] == 400


def test_web_deeply_nested_program_is_a_400(server):
    code = "PROGRAM p\nVAR x : BOOL; END_VAR\nx := " + "(" * 5000 + "TRUE" + ")" * 5000 + ";\nEND_PROGRAM"
    assert req(server, "POST", "/api/check", {"code": code, "station": "conveyor"})[0] == 400
