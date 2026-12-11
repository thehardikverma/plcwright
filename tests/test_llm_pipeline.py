import json

import pytest

from plcwright.examples import best_match, get_example
from plcwright.llm import Completion, InvalidResponseError, LLMError, ProviderConfig, Usage
from plcwright.llm.prompts import build_messages, repair_messages
from plcwright.pipeline import problems_for_repair, resolve_station, run
from plcwright.stations import get_station

GOOD = get_example("motor_start_stop").code
BAD = GOOD.replace("AND NOT E_STOP", "")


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

    def chat(chain, messages, **kw):
        seen.append(messages)
        return replies[len(seen) - 1]

    r = run("motor start stop", ProviderConfig("groq", "k"), "conveyor", max_repairs=2, chat=chat)
    assert len(seen) == 2 and r.verdict == "pass" and r.source == "llm"
    assert r.attempts and "SAF002" in " ".join(r.attempts[0].problems)
    assert "repair" in " ".join(r.notes)


def test_llm_pipeline_error():
    def chat(chain, messages, **kw):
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
        "make it work",
        ProviderConfig("groq", api_key="k", model="m"),
        chat=lambda chain, msgs, **kw: f"```\n{code}\n```",
    )
    assert res.station.id == "tank"
    assert res.verdict == "pass"


def test_no_matching_scenarios_is_a_warning():
    code = "PROGRAM P\nVAR_INPUT A : BOOL; END_VAR\nVAR_OUTPUT Q : BOOL; END_VAR\nQ := A;\nEND_PROGRAM\n"
    res = run("", station="tank", code=code)
    assert not res.scenarios
    assert res.verdict != "pass"
    assert any("No simulation scenario" in n for n in res.notes)


def _completion(text, provider="groq", model="m", inp=100, out=50, failed=None):
    return Completion(text, Usage(inp, out), provider, model, latency_ms=5, failed=failed or [])


def test_usage_and_cost_are_aggregated_over_all_calls():
    replies = [
        _completion(f"```\n{BAD}```", "openai", "gpt-5-mini", 1000, 500),
        _completion(f"```\n{GOOD}```", "openai", "gpt-5-mini", 1500, 400),
    ]
    r = run("motor", ProviderConfig("openai", "k"), "conveyor", max_repairs=1, chat=lambda c, m, **kw: replies.pop(0))
    u = r.to_dict()["usage"]
    assert u["calls"] == 2 and u["input_tokens"] == 2500 and u["output_tokens"] == 900 and u["total_tokens"] == 3400
    assert u["cost_usd"] == pytest.approx((2500 * 0.25 + 900 * 2.0) / 1e6)
    assert u["cost_is_estimate"] and "approximate" in u["cost_note"]
    json.dumps(r.to_dict())


def test_unknown_model_cost_is_none_and_offline_has_no_usage():
    r = run(
        "m",
        ProviderConfig("openai", "k", "mystery"),
        "conveyor",
        chat=lambda c, m, **kw: _completion(f"```\n{GOOD}```", "openai", "mystery"),
    )
    assert r.usage["cost_usd"] is None and r.usage["calls"] == 1
    assert run("conveyor").usage["calls"] == 0


def test_fallback_is_reported_and_used_provider_shown():
    done = _completion(
        f"```\n{GOOD}```",
        "gemini",
        "gemini-flash-latest",
        failed=[{"provider": "groq", "model": "x", "kind": "rate_limit", "error": "429"}],
    )
    r = run(
        "motor",
        ProviderConfig("groq", "k"),
        "conveyor",
        fallbacks=[ProviderConfig("gemini", "k2")],
        chat=lambda c, m, **kw: done,
    )
    assert r.provider["provider"] == "gemini" and any("groq failed (rate_limit); used gemini" in n for n in r.notes)
    assert r.usage["fallbacks"][0]["provider"] == "groq"


def test_chain_contains_main_provider_then_fallbacks():
    seen = []
    run(
        "motor",
        ProviderConfig("groq", "k"),
        "conveyor",
        fallbacks=[ProviderConfig("xai", "k")],
        chat=lambda c, m, **kw: seen.append([x.provider for x in c]) or _completion(f"```\n{GOOD}```"),
    )
    assert seen == [["groq", "xai"]]


def test_events_stream_tokens_and_stages():
    events = []

    def chat(chain, messages, on_token=None, on_event=None):
        for piece in ("PRO", "GRAM"):
            on_token(piece)
        return _completion(f"```\n{GOOD}```")

    r = run("motor", ProviderConfig("groq", "k"), "conveyor", chat=chat, on_event=events.append)
    types = [e["type"] for e in events]
    assert types.count("token") == 2 and "".join(e["text"] for e in events if e["type"] == "token") == "PROGRAM"
    assert [e["stage"] for e in events if e["type"] == "stage"] == [
        "generate",
        "verify",
        "done",
    ] and r.verdict == "pass"


def test_reply_without_program_gets_one_follow_up():
    replies = ["Sorry, here is some prose only.", f"```iecst\n{GOOD}```"]
    seen = []

    def chat(chain, messages, **kw):
        seen.append(messages)
        return replies[len(seen) - 1]

    r = run("motor", ProviderConfig("groq", "k"), "conveyor", max_repairs=1, chat=chat)
    assert r.verdict == "pass" and len(seen) == 2 and "unusable" in seen[1][-1]["content"]
    assert any("no complete program" in n for n in r.notes)
    # without repair budget the extraction error is reported instead
    r = run("motor", ProviderConfig("groq", "k"), "conveyor", max_repairs=0, chat=lambda c, m, **kw: "prose")
    assert r.verdict == "fail" and "PROGRAM" in r.error


def test_unusable_follow_up_reports_error():
    r = run("motor", ProviderConfig("groq", "k"), "conveyor", max_repairs=1, chat=lambda c, m, **kw: "still prose")
    assert r.verdict == "fail" and r.error and r.code == ""
    _ = InvalidResponseError
