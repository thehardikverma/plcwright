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
    httpd = make_server("127.0.0.1", 0)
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
    assert all(isinstance(v, bool) for v in meta["env_keys"].values())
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


def test_web_security(server, capfd):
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
                "provider": "openai",
                "api_key": "sk-TOPSECRET-123",
                "model": "m",
                "base_url": "http://127.0.0.1:9/v1",
            },
        },
    )
    assert s == 200 and d["error"] and "sk-TOPSECRET-123" not in json.dumps(d)
    assert d["provider"]["has_key"] is True
    err = capfd.readouterr().err
    assert "sk-TOPSECRET-123" not in err and "POST /api/run" in err


def test_provider_from_request_validates_shape():
    import pytest

    from plcwright.web.server import provider_from_request

    with pytest.raises(ValueError):
        provider_from_request({"provider": "groq"})
    with pytest.raises(ValueError):
        provider_from_request({"provider": {"provider": "groq", "api_key": 123}})
    cfg = provider_from_request({"provider": {"provider": "groq", "api_key": " gsk_TESTKEY ", "model": "m"}})
    assert cfg.api_key == "gsk_TESTKEY" and "TESTKEY" not in repr(cfg)
