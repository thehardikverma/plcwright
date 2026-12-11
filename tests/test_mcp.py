"""MCP server: JSON-RPC handshake, tool listing and tool calls over stdio."""

import io
import json

from plcwright.examples import get_example
from plcwright.mcp import TOOLS, Server, serve_stdio


def rpc(server, method, params=None, mid=1):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    return server.handle(msg)


def test_initialize_and_list():
    s = Server()
    r = rpc(s, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
    assert r["result"]["protocolVersion"] == "2025-06-18"
    assert r["result"]["capabilities"]["tools"] == {"listChanged": False}
    assert rpc(s, "initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == "2025-11-25"
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None and s.initialized
    names = [t["name"] for t in rpc(s, "tools/list")["result"]["tools"]]
    assert names == [t["name"] for t in TOOLS] and "prove_program" in names
    assert rpc(s, "ping")["result"] == {}


def test_tool_calls():
    s = Server()
    code = get_example("star_delta").code
    r = rpc(s, "tools/call", {"name": "prove_program", "arguments": {"code": code}})["result"]
    assert (
        not r["isError"]
        and r["structuredContent"]["ok"]
        and r["content"][0]["text"].startswith("6/6 properties hold (proof")
    )
    r = rpc(s, "tools/call", {"name": "check_program", "arguments": {"code": code}})["result"]
    assert r["structuredContent"]["summary"]["verdict"] == "pass"
    r = rpc(
        s,
        "tools/call",
        {"name": "chaos_test", "arguments": {"code": code, "faults": ["jitter=30ms"], "seed": 1}},
    )["result"]
    assert "Chaos safety score 100.0%" in r["content"][0]["text"]
    r = rpc(s, "tools/call", {"name": "generate_program", "arguments": {"task": "tank level with a pump"}})["result"]
    assert "PROGRAM" in r["structuredContent"]["code"]
    r = rpc(s, "tools/call", {"name": "list_stations", "arguments": {}})["result"]
    assert len(r["structuredContent"]["stations"]) >= 4
    r = rpc(s, "tools/call", {"name": "get_example", "arguments": {"id": "traffic_light"}})["result"]
    assert "PROGRAM" in r["structuredContent"]["code"]
    assert "examples" in rpc(s, "tools/call", {"name": "get_example"})["result"]["structuredContent"]


def test_tool_errors():
    s = Server()
    r = rpc(s, "tools/call", {"name": "prove_program", "arguments": {"code": "garbage"}})["result"]
    assert r["isError"] and r["content"][0]["text"].startswith("error:")
    assert rpc(s, "tools/call", {"name": "get_example", "arguments": {"id": "x"}})["result"]["isError"]
    assert rpc(s, "tools/call", {"name": "nope"})["error"]["code"] == -32602
    assert "missing" in rpc(s, "tools/call", {"name": "prove_program", "arguments": {}})["error"]["message"]
    assert "unknown" in rpc(s, "tools/call", {"name": "list_stations", "arguments": {"key": "x"}})["error"]["message"]
    assert rpc(s, "bogus")["error"]["code"] == -32601
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/whatever"}) is None
    assert s.handle({"id": 3})["error"]["code"] == -32600
    assert s.handle([1])["error"]["code"] == -32600


def test_stdio_transport():
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        "",
        "not json",
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps([{"jsonrpc": "2.0", "id": 2, "method": "ping"}, {"jsonrpc": "2.0", "method": "x"}]),
    ]
    out = io.StringIO()
    serve_stdio(io.StringIO("\n".join(lines) + "\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert replies[0]["result"]["serverInfo"]["name"] == "plcwright"
    assert replies[1]["error"]["code"] == -32700
    assert replies[2] == [{"jsonrpc": "2.0", "id": 2, "result": {}}]
    assert len(replies) == 3


def test_diff_and_why_tools():
    from pathlib import Path

    lab = Path(__file__).parent.parent / "docs" / "lab"
    bug, fixed = (lab / "sorter_restart_bug.st").read_text(), (lab / "sorter_fixed.st").read_text()
    s = Server()
    r = rpc(s, "tools/call", {"name": "diff_programs", "arguments": {"old_code": bug, "new_code": fixed}})["result"]
    assert not r["isError"] and r["structuredContent"]["verdict"] == "different"
    assert r["content"][0]["text"].startswith("Programs DIFFER on RUN_LAMP, MOTOR")
    r = rpc(s, "tools/call", {"name": "diff_programs", "arguments": {"old_code": bug, "new_code": bug}})["result"]
    assert r["content"][0]["text"].startswith("Verdict: equivalent")
    tank = get_example("tank_level").code
    args = {"code": tank, "target": "PUMP", "state": {"hhlatch": True}, "fixed": {"RESET_PB": False}}
    r = rpc(s, "tools/call", {"name": "why_not", "arguments": args})["result"]
    assert (
        r["structuredContent"]["verdict"] == "impossible" and "Blocked by line 43: HHLATCH" in r["content"][0]["text"]
    )
    r = rpc(s, "tools/call", {"name": "why_not", "arguments": {"code": tank, "target": "PUMP"}})["result"]
    assert r["content"][0]["text"].startswith("PUMP can turn ON after 1 scan(s).")
