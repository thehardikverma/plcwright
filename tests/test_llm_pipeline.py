import json

import pytest

from plcwright.examples import best_match, get_example
from plcwright.llm import PROVIDERS, LLMError, ProviderConfig, config_from_env, extract_code, generate, redact
from plcwright.llm import providers as P
from plcwright.llm.prompts import SYSTEM_PROMPT, build_messages, repair_messages
from plcwright.pipeline import problems_for_repair, resolve_station, run
from plcwright.stations import get_station

GOOD = get_example("motor_start_stop").code
BAD = GOOD.replace("AND NOT E_STOP", "")


def test_extract_code_variants():
    assert extract_code(f"Here:\n```iecst\n{GOOD}```\n- bullet").startswith("PROGRAM MotorStartStop")
    assert extract_code(f"```\n{GOOD}\n```").startswith("PROGRAM")
    assert extract_code("blah PROGRAM X\nEND_PROGRAM blah") == "PROGRAM X\nEND_PROGRAM\n"
    with pytest.raises(LLMError):
        extract_code("no code here")


def test_redact():
    assert "sk-secret123" not in redact("bad key sk-secret123 used", "sk-secret123")
    assert redact("Authorization: Bearer abcdefghijkl", "") == "Authorization: Bearer ***"
    assert redact("url?key=AIzaSyabcdefgh", "") == "url?key=***"


def test_config_repr_hides_key():
    cfg = ProviderConfig("groq", "gsk_supersecret")
    assert "gsk_supersecret" not in repr(cfg)
    assert cfg.public() == {
        "provider": "groq",
        "model": PROVIDERS["groq"].default_model,
        "base_url": PROVIDERS["groq"].default_base_url,
        "has_key": True,
    }
    with pytest.raises(LLMError):
        ProviderConfig("nope")


def test_config_from_env(monkeypatch):
    for v in (
        "PLCWRIGHT_PROVIDER",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "OPENAI_API_KEY",
        "OLLAMA_HOST",
        "PLCWRIGHT_MODEL",
        "OPENAI_BASE_URL",
        "OPENAI_MODEL",
        "OLLAMA_MODEL",
    ):
        monkeypatch.delenv(v, raising=False)
    assert config_from_env().provider == "offline"
    monkeypatch.setenv("GROQ_API_KEY", "k1")
    assert config_from_env().provider == "groq" and config_from_env().api_key == "k1"
    monkeypatch.setenv("OLLAMA_HOST", "myhost:11434")
    assert config_from_env("ollama").base_url == "http://myhost:11434"
    monkeypatch.setenv("PLCWRIGHT_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("OPENAI_MODEL", "local-model")
    c = config_from_env()
    assert (c.provider, c.base_url, c.model) == ("openai", "http://localhost:1234/v1", "local-model")


@pytest.fixture
def fake_post(monkeypatch):
    calls = []

    def _post(url, payload, headers, timeout, secret):
        calls.append({"url": url, "payload": payload, "headers": headers})
        if "generateContent" in url:
            return {"candidates": [{"content": {"parts": [{"text": f"```\n{GOOD}```"}]}}]}
        if url.endswith("/api/chat"):
            return {"message": {"content": GOOD}}
        return {"choices": [{"message": {"content": GOOD}}]}

    monkeypatch.setattr(P, "_post", _post)
    return calls


def test_providers_request_shapes(fake_post):
    msgs = build_messages("run a motor", get_station("conveyor"))
    assert "PROGRAM" in generate(ProviderConfig("gemini", "AIzaKEY"), msgs)
    g = fake_post[-1]
    assert "AIzaKEY" not in g["url"] and g["headers"]["x-goog-api-key"] == "AIzaKEY"
    assert g["payload"]["systemInstruction"]["parts"][0]["text"].startswith(SYSTEM_PROMPT[:40])
    generate(ProviderConfig("groq", "gsk"), msgs)
    assert (
        fake_post[-1]["url"].endswith("/chat/completions") and fake_post[-1]["headers"]["Authorization"] == "Bearer gsk"
    )
    generate(ProviderConfig("ollama"), msgs)
    assert fake_post[-1]["url"] == "http://localhost:11434/api/chat" and fake_post[-1]["payload"]["stream"] is False
    generate(ProviderConfig("openai", "", "local", "http://localhost:1234/v1"), msgs)
    assert "Authorization" not in fake_post[-1]["headers"]


def test_provider_errors():
    with pytest.raises(LLMError, match="API key"):
        generate(ProviderConfig("gemini"), [])
    with pytest.raises(LLMError, match="model"):
        generate(ProviderConfig("openai", "k"), [])
    with pytest.raises(LLMError):
        generate(ProviderConfig("offline"), [])


def test_http_error_is_redacted(monkeypatch):
    import io
    import urllib.error

    def boom(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b'{"error":"bad key gsk_LEAK"}'))

    monkeypatch.setattr(P.urllib.request, "urlopen", boom)
    with pytest.raises(LLMError) as ei:
        generate(ProviderConfig("groq", "gsk_LEAK"), [{"role": "user", "content": "x"}])
    assert "gsk_LEAK" not in str(ei.value) and "401" in str(ei.value) and "rejected" in str(ei.value)


def test_prompts_include_contract():
    st = get_station("star_delta")
    sys_msg = build_messages("x", st)[0]["content"]
    assert "STAR_K / DELTA_K" in sys_msg and "MAIN_K" in sys_msg
    rep = repair_messages("x", st, "PROGRAM A END_PROGRAM", ["p1", "p2"])
    assert rep[-1]["role"] == "user" and "- p1" in rep[-1]["content"]


def test_best_match():
    assert best_match("sort tall boxes with a diverter")[0].id == "conveyor_sorting"
    assert best_match("count 5 boxes batch")[0].id == "batch_counter"
    assert best_match("water tank level")[0].id == "tank_level"
    assert best_match("show me the unsafe demo")[0].id == "unsafe_conveyor"
    assert not best_match("random words")[0].unsafe


def test_offline_pipeline():
    r = run("Start the conveyor; when the box sensor sees a box, stop for 2 seconds then restart")
    assert r.source == "offline:conveyor_box_pause" and r.verdict == "pass"
    d = r.to_dict()
    json.dumps(d)  # serialisable
    assert d["summary"]["scenarios_total"] >= 6 and d["compile"]["ok"]


def test_user_code_pipeline_and_failures():
    r = run("", code=BAD, station="conveyor")
    assert r.source == "user" and r.verdict == "fail"
    assert any(f.rule == "SAF002" for f in r.findings)
    r = run("", code="PROGRAM X\nVAR a : BOOL; END_VAR\na := b;\nEND_PROGRAM", station="conveyor")
    assert not r.compile.ok and r.scenarios == [] and "compile" in r.error
    r = run("", code="PROGRAM X\nVAR a : BOOL END_VAR\nEND_PROGRAM")
    assert r.verdict == "fail" and r.error


def test_llm_pipeline_with_repair():
    replies = [f"```\n{BAD}```", f"```\n{GOOD}```"]
    seen = []

    def chat(cfg, messages):
        seen.append(messages)
        return replies[len(seen) - 1]

    r = run("motor start stop", ProviderConfig("groq", "k"), "conveyor", max_repairs=2, chat=chat)
    assert len(seen) == 2 and r.verdict == "pass" and r.source == "llm"
    assert r.attempts and "SAF002" in " ".join(r.attempts[0].problems)
    assert "repair" in " ".join(r.notes)


def test_llm_pipeline_error():
    def chat(cfg, messages):
        raise LLMError("HTTP 429 (rate limited)")

    r = run("motor", ProviderConfig("groq", "k"), chat=chat)
    assert r.verdict == "fail" and "429" in r.error and r.code == ""


def test_problems_for_repair_and_resolve_station():
    r = run("", code=BAD, station="conveyor")
    probs = problems_for_repair(r.compile, r.findings, r.scenarios)
    assert any("SAF002" in p for p in probs) and any("simulation" in p for p in probs)
    assert resolve_station("auto", "tank level").id == "tank"
    assert resolve_station(None, "", get_example("star_delta").code).id == "star_delta"
    assert resolve_station("auto", "tank", "not st code").id == "tank"


def test_task_keywords_match_whole_words():
    star = get_station("star_delta")
    assert star.task_score("start the motor") == 0
    assert star.task_score("star-delta starter for a motor") >= 1
    assert get_station("conveyor").task_score("sorting boxes with a diverter") >= 3
    assert resolve_station(None, "motor start stop with emergency stop", None).id == "conveyor"


def test_llm_station_follows_generated_io():
    code = get_example("tank_level").code
    res = run(
        "make it work", ProviderConfig("groq", api_key="k", model="m"), chat=lambda cfg, msgs: f"```\n{code}\n```"
    )
    assert res.station.id == "tank"
    assert res.verdict == "pass"


def test_no_matching_scenarios_is_a_warning():
    code = "PROGRAM P\nVAR_INPUT A : BOOL; END_VAR\nVAR_OUTPUT Q : BOOL; END_VAR\nQ := A;\nEND_PROGRAM\n"
    res = run("", station="tank", code=code)
    assert not res.scenarios
    assert res.verdict != "pass"
    assert any("No simulation scenario" in n for n in res.notes)
