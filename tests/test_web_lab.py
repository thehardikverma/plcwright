"""Web API for the ideas lab: /api/prove and /api/chaos (token, limits, validation, results)."""

from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

import pytest

from plcwright.examples import BY_ID
from plcwright.web import lab
from plcwright.web import server as srv

DOCS_LAB = Path(__file__).parent.parent / "docs" / "lab"


class Client:
    def __init__(self, **kw):
        self.httpd = srv.make_server("127.0.0.1", 0, **kw)
        self.port = self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def post(self, path, body, token=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        h = {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"}
        if token:
            h["Authorization"] = f"Bearer {token}"
        c.request("POST", path, body=json.dumps(body), headers=h)
        r = c.getresponse()
        return r.status, json.loads(r.read()), r

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def make():
    made = []

    def factory(**kw):
        kw.setdefault("rate_limit", 0)
        c = Client(**kw)
        made.append(c)
        return c

    yield factory
    for c in made:
        c.close()


def test_prove_finds_the_restart_bug_with_a_counterexample(make):
    st, d, _ = make().post("/api/prove", {"example": "sorter_restart_bug"})
    assert st == 200 and d["ok"] is False and d["complete"] is True
    by = {p["name"]: p for p in d["properties"]}
    bad = by["no unexpected start of MOTOR"]
    assert bad["status"] == "violated" and bad["confirmed"] is True
    assert len(bad["counterexample"]) == 3 and bad["counterexample"][-1]["outputs"]["MOTOR"] is True
    assert any(s["timer_events"] for s in bad["counterexample"]) and bad["replay"][-1]["t_ms"] > 0
    assert {p["status"] for p in d["properties"]} == {"proved", "violated"}
    assert any(g["reachable"] is True and g["witness"] for g in d["reach"])


def test_prove_proves_a_good_example_and_takes_custom_rules(make):
    st, d, _ = make().post(
        "/api/prove",
        {
            "example": "star_delta",
            "properties": ["E_STOP -> NOT MAIN_K"],
            "specs": "STAR_K and DELTA_K must never be on together",
            "reach": ["DELTA_K"],
        },
    )
    assert st == 200, d
    assert d["ok"] is True and all(p["status"] in ("proved", "bounded") for p in d["properties"])


def test_prove_accepts_code_and_station(make):
    code = BY_ID["motor_start_stop"].code
    st, d, _ = make().post("/api/prove", {"code": code, "station": "none", "properties": ["E_STOP -> NOT MOTOR"]})
    assert st == 200 and d["properties"][0]["status"] == "proved"


def test_chaos_finds_the_tank_overflow(make):
    st, d, _ = make().post("/api/chaos", {"example": "tank_no_hh", "fuzz": 5, "seed": 3})
    assert st == 200 and d["ok"] is False and d["seed"] == 3 and d["fuzz_runs"] == 5
    errs = [f for f in d["findings"] if f["severity"] == "ERROR"]
    assert errs and all(f["hint"] and f["fault"] for f in errs)
    assert d["faults"] and d["score"] < 100 and d["baseline_safe"] is True


def test_chaos_good_example_and_custom_faults(make):
    c = make()
    st, d, _ = c.post("/api/chaos", {"example": "tank_level", "faults": ["stuck:LEVEL_HIGH=0@30s"]})
    assert st == 200 and d["ok"] is True and [f["fault"] for f in d["faults"]] == ["LEVEL_HIGH stuck OFF @30s"]
    st, d, _ = c.post(
        "/api/chaos", {"code": BY_ID["tank_level"].code, "faults": "break:E_STOP", "scenarios": ["estop"]}
    )
    assert st == 200 and d["runs"] >= 1


@pytest.mark.parametrize(
    ("path", "body", "message"),
    [
        ("/api/prove", {}, "no program"),
        ("/api/prove", {"code": "   "}, "no program"),
        ("/api/prove", {"example": "nope"}, "unknown example"),
        ("/api/prove", {"example": 5}, "example id"),
        ("/api/prove", {"code": "PROGRAM x"}, "line 1"),
        ("/api/prove", {"example": "star_delta", "properties": "NOT_A_SIGNAL AND"}, ""),
        ("/api/prove", {"example": "star_delta", "properties": [1]}, "list of strings"),
        ("/api/prove", {"example": "star_delta", "specs": ["x"] * 21}, "at most"),
        ("/api/prove", {"example": "star_delta", "reach": ["x" * 401]}, "at most 400"),
        ("/api/prove", {"example": "star_delta", "time_limit": "soon"}, "number"),
        ("/api/prove", {"example": "star_delta", "max_depth": -1}, "zero or more"),
        ("/api/prove", {"example": "star_delta", "time_limit": True}, "number"),
        ("/api/prove", {"example": "star_delta", "station": 3}, "station"),
        ("/api/chaos", {"example": "tank_level", "faults": ["bogus"]}, "cannot read fault"),
        ("/api/chaos", {"example": "tank_level", "faults": ["stuck:NOT_A_SIGNAL=1@2s"]}, "NOT_A_SIGNAL"),
        ("/api/chaos", {"example": "tank_level", "fuzz": "many"}, "number"),
        ("/api/chaos", {"code": "PROGRAM x"}, "line 1"),
    ],
)
def test_bad_requests_are_400s_with_a_message(make, path, body, message):
    st, d, _ = make().post(path, body)
    assert st == 400 and message in d["error"], d


def test_limits_cap_expensive_options(monkeypatch):
    seen = {}
    monkeypatch.setattr("plcwright.formal.prove", lambda code, **kw: seen.update(kw) or _Stub())
    lab.prove_request({"example": "star_delta", "time_limit": 9999, "max_depth": 10**6, "max_states": 10**9})
    assert seen["time_limit_s"] == lab.PROVE_TIME[1] and seen["max_depth"] == lab.PROVE_DEPTH[1]
    assert seen["max_states"] == lab.PROVE_STATES
    monkeypatch.setattr("plcwright.chaos.chaos", lambda code, **kw: seen.update(kw) or _Stub())
    lab.chaos_request({"example": "tank_level", "fuzz": 10**6, "time_limit": 10**6, "seed": 10**12})
    assert seen["fuzz"] == lab.MAX_FUZZ and seen["max_seconds"] == lab.CHAOS_TIME[1] and seen["seed"] == 2**31 - 1


class _Stub:
    def to_dict(self):
        return {}


def test_lab_endpoints_share_token_rate_limit_and_concurrency(make):
    c = make(token="lab-token", rate_limit=2, max_concurrent=1)
    body = {"example": "star_delta", "max_depth": 3}
    assert c.post("/api/prove", body)[0] == 401 and c.post("/api/chaos", {"example": "tank_level"})[0] == 401
    assert c.post("/api/prove", body, "lab-token")[0] == 200
    assert c.post("/api/prove", body, "lab-token")[0] == 200
    st, d, r = c.post("/api/chaos", {"example": "tank_level"}, "lab-token")
    assert st == 429 and d["kind"] == "rate_limit" and r.getheader("Retry-After")

    c2 = make(max_concurrent=1)
    slots = c2.httpd.RequestHandlerClass.slots
    assert slots.acquire(blocking=False)
    try:
        for path in ("/api/prove", "/api/chaos"):
            st, d, _ = c2.post(path, {"example": "tank_level"})
            assert st == 429 and d["kind"] == "busy"
    finally:
        slots.release()
    assert c2.post("/api/prove", body)[0] == 200


def test_meta_lists_the_samples_and_theme_assets_are_served(make):
    import urllib.request

    c = make()
    meta = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{c.port}/api/meta").read())
    assert [s["id"] for s in meta["samples"]] == ["sorter_restart_bug", "tank_no_hh"]
    for asset in ("lab.js", "theme.js"):
        assert urllib.request.urlopen(f"http://127.0.0.1:{c.port}/static/{asset}").status == 200


def test_samples_still_behave_as_documented():
    """The bundled samples are copies of docs/lab/*.st; they must keep their documented flaw."""
    for s in lab.SAMPLES:
        assert s.code.strip() and s.station
        doc = DOCS_LAB / f"{s.id}.st"
        if doc.is_file():
            assert s.code == doc.read_text(encoding="utf-8"), f"{s.id}.st drifted from docs/lab"
