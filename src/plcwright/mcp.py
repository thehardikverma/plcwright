"""Model Context Protocol server: lets any MCP-capable AI agent (Claude Desktop, Cursor, VS Code,
custom agents) use PLCwright as a tool to check, prove and chaos-test PLC programs.

Transport: newline-delimited JSON-RPC 2.0 on stdin/stdout (the MCP "stdio" transport).
Standard library only. Start it with ``plcwright mcp`` and register it in your client, e.g.::

    {"mcpServers": {"plcwright": {"command": "plcwright", "args": ["mcp"]}}}

The generate tool uses the provider configured in the server's environment (bring your own key);
API keys are never accepted as tool arguments, so they cannot leak into an agent transcript.
"""

from __future__ import annotations

import json
import sys
import traceback
from collections.abc import Callable
from typing import IO, Any

from . import __version__

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

_CODE = {"type": "string", "description": "IEC 61131-3 Structured Text: one PROGRAM ... END_PROGRAM"}
_STATION = {
    "type": "string",
    "description": "simulated station: auto (default), conveyor, tank, traffic, star_delta",
    "default": "auto",
}


def _tool(name: str, description: str, props: dict, required: list[str], read_only: bool = True) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": props, "required": required, "additionalProperties": False},
        "annotations": {"readOnlyHint": read_only, "openWorldHint": False},
    }


TOOLS = [
    _tool(
        "check_program",
        "Compile-check, safety-lint and simulate a Structured Text program on a virtual machine. "
        "Returns the verdict, compiler messages, safety findings with fix hints and scenario results.",
        {"code": _CODE, "station": _STATION, "task": {"type": "string", "description": "optional task text"}},
        ["code"],
    ),
    _tool(
        "prove_program",
        "Formally verify safety properties for ALL input sequences and timer outcomes (explicit-state model "
        "checking). Station safety rules are included automatically. Returns proved/violated per property with "
        "a shortest counterexample.",
        {
            "code": _CODE,
            "station": _STATION,
            "properties": {
                "type": "array",
                "items": {"type": "string"},
                "description": "ST boolean invariants; '->' means implies; PREV/RISE/FALL/EVER/SINCE and the timed "
                "HELD(x, ms)/RESPONDS(trigger, response, ms[, abort]) allowed, e.g. 'E_STOP -> NOT MOTOR', "
                "'MOTOR -> SINCE(START_PB, STOP_PB OR E_STOP)', 'RESPONDS(START_PB, MOTOR, 100, E_STOP)'",
            },
            "specs": {
                "type": "array",
                "items": {"type": "string"},
                "description": "plain-English properties, e.g. 'STAR_K and DELTA_K must never be on together', "
                "'after START_PB, MOTOR is on within 100 ms unless E_STOP', 'if LEVEL_HIGH for 2 s then ALARM'",
            },
            "reach": {"type": "array", "items": {"type": "string"}, "description": "goals to show reachable"},
        },
        ["code"],
    ),
    _tool(
        "diff_programs",
        "Equivalence check: prove that a changed program behaves exactly like the original for ALL input "
        "sequences, or return the shortest input sequence where an output differs (with both programs' outputs).",
        {
            "old_code": _CODE,
            "new_code": _CODE,
            "ignore": {"type": "array", "items": {"type": "string"}, "description": "outputs allowed to change"},
            "allow": {
                "type": "array",
                "items": {"type": "string"},
                "description": "conditions under which outputs may differ, e.g. 'E_STOP' or 'OLD.PAUSED'",
            },
            "exact": {"type": "boolean", "default": False, "description": "compare timing with a fixed scan"},
        },
        ["old_code", "new_code"],
    ),
    _tool(
        "why_not",
        "Why won't it run? Shortest input sequence that makes an output (or condition) TRUE, or a proof that "
        "nothing can, with the conditions that block it and their line numbers.",
        {
            "code": _CODE,
            "target": {"type": "string", "description": "output name or condition, e.g. 'PUMP'"},
            "state": {
                "type": "object",
                "description": "internal variables at the start, e.g. {'HHLATCH': true} (online values)",
            },
            "fixed": {"type": "object", "description": "inputs held at one value, e.g. {'RESET_PB': false}"},
        },
        ["code", "target"],
    ),
    _tool(
        "chaos_test",
        "Inject field faults (stuck sensors, wire breaks, contact bounce, signal delay, scan jitter, PLC power "
        "loss) into the simulation and report unsafe behaviour with hardening advice.",
        {
            "code": _CODE,
            "station": _STATION,
            "faults": {
                "type": "array",
                "items": {"type": "string"},
                "description": "optional fault specs (default: full catalogue), e.g. 'stuck:BOX_SENSOR=1@2s', "
                "'break:E_STOP', 'jitter=50ms', 'blip@3s+200ms'",
            },
            "fuzz": {"type": "integer", "minimum": 0, "maximum": 500, "default": 0},
            "seed": {"type": "integer", "default": 0},
        },
        ["code"],
    ),
    _tool(
        "generate_program",
        "Turn a plain-English machine task into a checked Structured Text program using the LLM provider "
        "configured on the server (offline examples if none). Returns code plus the full check report.",
        {
            "task": {"type": "string", "description": "what the machine should do"},
            "station": _STATION,
            "provider": {"type": "string", "description": "provider id configured on the server (optional)"},
            "model": {"type": "string", "description": "model override (optional)"},
        },
        ["task"],
        read_only=False,
    ),
    _tool("list_stations", "List the simulated stations with their I/O contracts and safety metadata.", {}, []),
    _tool(
        "get_example",
        "Return a built-in example program by id, or list ids when 'id' is omitted.",
        {"id": {"type": "string"}},
        [],
    ),
]


# ---------------------------------------------------------------- tool implementations
def _check(args: dict) -> dict:
    from .pipeline import run

    r = run(args.get("task", ""), station=args.get("station", "auto"), code=args["code"])
    return r.to_dict(include_series=False)


def _prove(args: dict) -> dict:
    from .formal import prove

    return prove(
        args["code"],
        station=args.get("station", "auto"),
        properties=args.get("properties") or [],
        specs=args.get("specs") or [],
        reach=args.get("reach") or [],
        time_limit_s=30.0,
    ).to_dict()


def _diff(args: dict) -> dict:
    from .formal.equiv import diff_prove

    return diff_prove(
        args["old_code"],
        args["new_code"],
        ignore=args.get("ignore") or [],
        allow=args.get("allow") or [],
        mode="exact" if args.get("exact") else None,
        time_limit_s=30.0,
    ).to_dict()


def _why(args: dict) -> dict:
    from .formal.why import why_not

    return why_not(
        args["code"],
        args["target"],
        initial={str(k).upper(): v for k, v in (args.get("state") or {}).items()},
        fixed={str(k).upper(): v for k, v in (args.get("fixed") or {}).items()},
        time_limit_s=30.0,
    ).to_dict()


def _chaos(args: dict) -> dict:
    from .chaos import chaos

    return chaos(
        args["code"],
        station=args.get("station", "auto"),
        faults=args.get("faults") or None,
        fuzz=min(int(args.get("fuzz", 0)), 500),
        seed=int(args.get("seed", 0)),
        max_seconds=60.0,
    ).to_dict()


def _generate(args: dict) -> dict:
    from .llm import config_from_env
    from .pipeline import run

    cfg = config_from_env(args.get("provider") or None, args.get("model") or None)
    r = run(args["task"], cfg, station=args.get("station", "auto"))
    return r.to_dict(include_series=False)


def _stations(args: dict) -> dict:
    from .stations import STATIONS

    return {"stations": [{**s.to_dict(), "io_table": s.io_table()} for s in STATIONS.values()]}


def _example(args: dict) -> dict:
    from .examples import BY_ID, EXAMPLES

    if not args.get("id"):
        return {"examples": [e.to_dict() for e in EXAMPLES]}
    if args["id"] not in BY_ID:
        raise ValueError(f"unknown example '{args['id']}'. Available: {', '.join(BY_ID)}")
    return BY_ID[args["id"]].to_dict(with_code=True)


HANDLERS: dict[str, Callable[[dict], dict]] = {
    "check_program": _check,
    "prove_program": _prove,
    "diff_programs": _diff,
    "why_not": _why,
    "chaos_test": _chaos,
    "generate_program": _generate,
    "list_stations": _stations,
    "get_example": _example,
}


def _summary(name: str, data: dict) -> str:
    """Short human/LLM-readable headline placed before the JSON."""
    if name == "prove_program":
        bad = [p["name"] for p in data["properties"] if p["status"] == "violated"]
        mode = "proof" if data["complete"] else "bounded search"
        return (
            f"{len(data['properties']) - len(bad)}/{len(data['properties'])} properties hold ({mode}, "
            f"{data['states']} states)." + (f" VIOLATED: {', '.join(bad)}." if bad else "")
        )
    if name == "diff_programs":
        if data["verdict"] == "different":
            first = data["differences"][0]
            return (
                f"Programs DIFFER on {', '.join(d['output'] for d in data['differences'])}; first after "
                f"{first['scans']} scan(s): {first['output']} old={first['old']} new={first['new']}."
            )
        return f"Verdict: {data['verdict']} over {data['states']} paired states."
    if name == "why_not":
        if data["verdict"] == "reachable":
            return f"{data['target']} can turn ON after {len(data['witness'])} scan(s)."
        blockers = "; ".join(f"line {b['line']}: {b['condition']}" for b in data["blockers"][:3])
        return f"{data['target']}: {data['verdict']}." + (f" Blocked by {blockers}." if blockers else "")
    if name == "chaos_test":
        errs = [f["message"] for f in data["findings"] if f["severity"] == "ERROR"]
        return f"Chaos safety score {data['score']}% over {data['runs']} faulty runs." + (
            f" Unsafe: {'; '.join(errs[:3])}." if errs else ""
        )
    if name in ("check_program", "generate_program"):
        s = data.get("summary", {})
        return f"Verdict: {s.get('verdict')}; scenarios {s.get('scenarios_passed')}/{s.get('scenarios_total')} passed."
    return ""


# ---------------------------------------------------------------- JSON-RPC plumbing
class Server:
    def __init__(self) -> None:
        self.initialized = False

    def handle(self, msg: Any) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "invalid request")
        mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
        is_notification = "id" not in msg
        try:
            if method == "initialize":
                want = params.get("protocolVersion")
                result: dict = {
                    "protocolVersion": want if want in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "plcwright", "title": "PLCwright", "version": __version__},
                    "instructions": "Use check_program after writing PLC code, prove_program to get safety "
                    "guarantees for all inputs, and chaos_test to see how the program behaves with failing "
                    "sensors and wiring. Fix every ERROR before deploying.",
                }
            elif method == "notifications/initialized":
                self.initialized = True
                return None
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                result = self.call(params.get("name", ""), params.get("arguments") or {})
            elif is_notification:
                return None
            else:
                return _error(mid, -32601, f"method not found: {method}")
        except _RPCError as e:
            return _error(mid, e.code, str(e))
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def call(self, name: str, args: dict) -> dict:
        if name not in HANDLERS:
            raise _RPCError(-32602, f"unknown tool: {name}")
        schema = next(t for t in TOOLS if t["name"] == name)["inputSchema"]
        missing = [k for k in schema["required"] if k not in args]
        if missing:
            raise _RPCError(-32602, f"missing argument(s): {', '.join(missing)}")
        unknown = sorted(set(args) - set(schema["properties"]))
        if unknown:
            raise _RPCError(-32602, f"unknown argument(s): {', '.join(unknown)}")
        try:
            data = HANDLERS[name](args)
        except Exception as e:  # tool errors are reported to the model, not as protocol errors
            msg = str(e) or type(e).__name__
            return {"content": [{"type": "text", "text": f"error: {msg}"}], "isError": True}
        text = json.dumps(data, indent=1, default=str)
        head = _summary(name, data)
        return {
            "content": [{"type": "text", "text": f"{head}\n\n{text}" if head else text}],
            "structuredContent": data,
            "isError": False,
        }


class _RPCError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _error(mid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve_stdio(stdin: IO[str] | None = None, stdout: IO[str] | None = None) -> None:
    """Serve MCP over stdio until EOF. Logs go to stderr only (stdout carries the protocol)."""
    inp = stdin or sys.stdin
    out = stdout or sys.stdout
    server = Server()
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply: Any = _error(None, -32700, "parse error")
        else:
            if isinstance(msg, list):  # JSON-RPC batch (older protocol versions)
                reply = [r for r in (server.handle(m) for m in msg) if r is not None] or None
            else:
                try:
                    reply = server.handle(msg)
                except Exception:  # pragma: no cover - last-resort guard, keep the server alive
                    traceback.print_exc(file=sys.stderr)
                    reply = _error(msg.get("id") if isinstance(msg, dict) else None, -32603, "internal error")
        if reply is not None:
            out.write(json.dumps(reply, default=str) + "\n")
            out.flush()
