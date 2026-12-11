"""Property-based tests: the HTTP API and the verification pipeline must never crash on hostile input.

Whatever arrives, the server answers with a 4xx/2xx JSON error or result (never 500), and the pipeline returns a
result (compile errors and findings are fine; exceptions are not)."""

from __future__ import annotations

import http.client
import json
import threading

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from plcwright.pipeline import run
from plcwright.stations import STATIONS
from plcwright.web.server import make_server

FUZZ = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])

json_scalars = st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=40)
json_values = st.recursive(
    json_scalars,
    lambda kids: st.lists(kids, max_size=4) | st.dictionaries(st.text(max_size=12), kids, max_size=4),
    max_leaves=12,
)
# Provider objects that never need the network: offline, unknown ids, wrong types, local providers that the
# policy blocks when local providers are disabled.
providers = st.one_of(
    json_values,
    st.fixed_dictionaries(
        {"provider": st.sampled_from(["offline", "nope", "", "groq", "ollama", "compatible"])},
        optional={
            "api_key": json_scalars,
            "model": json_scalars,
            "base_url": st.sampled_from(["", "http://169.254.169.254/", "ftp://x", "http://[::1]/", "not a url"]),
            "temperature": json_values,
            "max_tokens": json_values,
            "timeout": json_values,
        },
    ),
)
bodies = st.fixed_dictionaries(
    {},
    optional={
        "task": json_values | st.sampled_from(["conveyor", "tank level", "x" * 5000]),
        "code": json_values,
        "station": json_values | st.sampled_from(["auto", "conveyor", "tank", "nope"]),
        "repairs": json_values,
        "provider": providers,
        "fallbacks": json_values | st.lists(providers, max_size=4),
    },
)


@pytest.fixture(scope="module")
def port():
    # Local providers disabled, so a fuzzed "ollama" config is refused instead of reaching the (fake) network.
    httpd = make_server("127.0.0.1", 0, rate_limit=0, max_concurrent=0, allow_local_providers=False)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_port
    httpd.shutdown()
    httpd.server_close()


def post(port: int, path: str, raw: bytes, ctype: str = "application/json") -> int:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request("POST", path, body=raw, headers={"Host": f"127.0.0.1:{port}", "Content-Type": ctype})
    r = c.getresponse()
    body = r.read()
    assert r.getheader("Content-Type", "").startswith(("application/json", "text/event-stream"))
    if r.getheader("Content-Type", "").startswith("application/json"):
        json.loads(body)
    return r.status


@FUZZ
@given(body=bodies, path=st.sampled_from(["/api/run", "/api/check", "/api/models", "/api/test", "/api/run/stream"]))
def test_api_never_returns_500(port, body, path, net):
    # groq without a key fails before the network; anything else that tries the network hits the fake one
    net.on("", {"error": {"message": "fake upstream"}})
    status = post(port, path, json.dumps(body).encode())
    assert status in (200, 400, 404, 413), (status, body)


@FUZZ
@given(raw=st.binary(max_size=300) | st.text(max_size=300).map(str.encode))
def test_api_survives_garbage_bodies(port, raw):
    assert post(port, "/api/check", raw) in (200, 400)


# --------------------------------------------------------------------------- pipeline / safety linter

ALL_IO = sorted({sig.name for s in STATIONS.values() for sig in [*s.inputs, *s.outputs]})
names = st.sampled_from(ALL_IO + ["X", "T1", "CNT"])
atoms = names | st.sampled_from(["TRUE", "FALSE", "0", "1", "T1.Q", "T#2s", "16#FF", "3.5"])
exprs = st.recursive(
    atoms,
    lambda e: (
        st.tuples(e, st.sampled_from([" AND ", " OR ", " XOR ", " = ", " + ", " / ", " MOD "]), e).map("".join)
        | e.map(lambda x: f"NOT ({x})")
        | e.map(lambda x: f"({x})")
    ),
    max_leaves=6,
)
stmts = st.recursive(
    st.tuples(names, exprs).map(lambda t: f"{t[0]} := {t[1]};")
    | exprs.map(lambda x: f"T1(IN := {x}, PT := T#1s);")
    | st.just("CNT := CNT + 1;"),
    lambda s: (
        st.tuples(exprs, st.lists(s, max_size=3)).map(lambda t: f"IF {t[0]} THEN {' '.join(t[1])} END_IF;")
        | st.tuples(st.lists(s, max_size=2)).map(lambda t: f"FOR CNT := 0 TO 3 DO {' '.join(t[0])} END_FOR;")
    ),
    max_leaves=8,
)


def program(io_in: list[str], io_out: list[str], body: list[str]) -> str:
    ins = "".join(f"  {n} : BOOL;\n" for n in io_in)
    outs = "".join(f"  {n} : BOOL;\n" for n in io_out)
    return (
        "PROGRAM main\nVAR_INPUT\n" + ins + "END_VAR\nVAR_OUTPUT\n" + outs + "END_VAR\n"
        "VAR\n  X : BOOL;\n  CNT : INT;\n  T1 : TON;\nEND_VAR\n" + "\n".join(body) + "\nEND_PROGRAM\n"
    )


@settings(max_examples=80, deadline=None)
@given(
    station=st.sampled_from(sorted(STATIONS)),
    body=st.lists(stmts, max_size=6),
    data=st.data(),
)
def test_pipeline_never_raises_on_generated_programs(station, body, data):
    s = STATIONS[station]
    ins = data.draw(st.lists(st.sampled_from(sorted(x.name for x in s.inputs)), unique=True))
    outs = data.draw(st.lists(st.sampled_from(sorted(x.name for x in s.outputs)), unique=True))
    r = run("fuzz", station=station, code=program(ins, outs, body), use_matiec=False)
    assert r.summary()["verdict"] in ("pass", "warn", "fail")
    for f in r.findings:
        assert f.rule.startswith("SAF") and f.severity in ("ERROR", "WARNING", "INFO")


@settings(max_examples=80, deadline=None)
@given(
    code=st.text(max_size=400)
    | st.lists(
        st.sampled_from(
            ["PROGRAM", "END_PROGRAM", "VAR", "END_VAR", ":=", ";", "IF", "THEN", "(", ")", "x", "1", "T#"]
        ),
        max_size=40,
    ).map(" ".join)
)
def test_pipeline_never_raises_on_arbitrary_text(code):
    r = run("fuzz", station="auto", code=code, use_matiec=False)
    assert r.summary()["verdict"] in ("pass", "warn", "fail")
