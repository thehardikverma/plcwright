"""CLI commands from the ideas lab: ``prove`` (model checking), ``chaos`` (fault injection) and ``mcp``.

Registered by :func:`register` from :mod:`plcwright.cli`; kept in their own module so the core CLI stays small.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .examples import BY_ID as EXAMPLES_BY_ID
from .stations import STATIONS


def _c(text: str, code: str) -> str:
    from .cli import c

    return c(text, code)


def load_code(ref: str) -> str:
    """Read an .st file, or a built-in example by id (``plcwright prove star_delta``)."""
    path = Path(ref)
    if path.is_file():
        return path.read_text(encoding="utf-8")
    if ref in EXAMPLES_BY_ID:
        return EXAMPLES_BY_ID[ref].code
    raise FileNotFoundError(f"{ref} is neither a file nor a built-in example ({', '.join(EXAMPLES_BY_ID)})")


def _kv(items: list[str] | None, multi: bool = False) -> dict:
    from .formal import parse_value

    out: dict[str, Any] = {}
    for it in items or []:
        if "=" not in it:
            raise ValueError(f"expected NAME=VALUE, got '{it}'")
        k, v = it.split("=", 1)
        out[k.strip().upper()] = [parse_value(x) for x in v.split(",")] if multi else parse_value(v)
    return out


def _fmt_values(d: dict) -> str:
    parts = []
    for k, v in d.items():
        if isinstance(v, bool):
            if v:
                parts.append(k)
        elif v:
            parts.append(f"{k}={v:g}" if isinstance(v, float) else f"{k}={v}")
    return ", ".join(parts) or "-"


# ---------------------------------------------------------------- prove
def cmd_prove(args: argparse.Namespace) -> int:
    from .formal import CheckerError, PropertyError, prove
    from .st import STSyntaxError

    try:
        code = load_code(args.file)
        res = prove(
            code,
            station=args.station,
            properties=args.prop or [],
            specs=args.spec or [],
            reach=args.reach or [],
            assume=args.assume or [],
            use_station_properties=not args.no_station_props,
            domains=_kv(args.domain, multi=True),
            fixed=_kv(args.fix),
            max_states=args.max_states,
            max_depth=args.max_depth,
            time_limit_s=args.time_limit,
        )
    except (FileNotFoundError, CheckerError, PropertyError, STSyntaxError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(res.to_dict(), indent=2, default=str))
        return 0 if res.ok else 1

    print(_c(f"== PLCwright prove: {res.program} ==", "1"))
    for n in res.notes:
        print(_c(f"note: {n}", "2"))
    combos = 1
    for dom in res.inputs.values():
        combos *= len(dom)
    mode = {
        "complete": "complete - results are proofs",
        "bounded": "bounded - no proof beyond this depth",
        "refuted": "stopped early - every property already has a counterexample",
        "error": "stopped - runtime error",
    }[res.stop_reason]
    print(
        f"explored {res.states:,} states / {res.transitions:,} transitions, depth {res.depth} scans, "
        f"{res.seconds:.2f} s ({mode})"
    )
    print(f"inputs   : {len(res.inputs)} ({combos} combinations every scan)")
    if res.timers:
        print(f"timers   : {', '.join(res.timers)} (any preset, any scan time)")
    if res.assumptions:
        print(f"assuming : {'; '.join(res.assumptions)}")
    print()
    colors = {"proved": "32;1", "bounded": "33;1", "violated": "31;1", "error": "31;1"}
    for r in res.results:
        print(f" {_c(r.status.upper().ljust(8), colors[r.status])} {r.prop.name}")
        print(_c(f"          {r.prop.text}", "2"))
        if r.status in ("violated", "error"):
            print(f"          {r.detail}")
            for i, s in enumerate(r.counterexample, 1):
                ev = f"  [{'; '.join(s.timer_events)}]" if s.timer_events else ""
                ins, outs = _fmt_values(s.inputs), _fmt_values(s.outputs)
                print(f"          scan {i:2d}: inputs {ins}{ev}  ->  outputs {outs}")
            if r.confirmed and r.replay:
                print(_c(f"          timed replay reproduces it at t = {r.replay[-1].t_ms} ms", "31"))
    for g in res.reach:
        state = {True: "yes", False: "NO (unreachable)", None: "not found within the bound"}[g.reachable]
        extra = f" after {len(g.witness)} scan(s)" if g.reachable else ""
        print(f" {_c('REACH'.ljust(8), '36')} {g.goal.name}: {state}{extra}")
        if g.reachable and args.witness:
            for i, s in enumerate(g.witness, 1):
                print(f"          scan {i:2d}: inputs {_fmt_values(s.inputs)}  ->  outputs {_fmt_values(s.outputs)}")
    if res.never_on:
        print(_c(f"\nnever ON in any reachable state: {', '.join(res.never_on)} (dead output?)", "33"))
    print()
    if res.ok:
        print(_c("all properties hold", "32;1") + ("" if res.complete else " (bounded)"))
    else:
        print(_c(f"{sum(not r.ok for r in res.results)} property(ies) violated", "31;1"))
    return 0 if res.ok else 1


# ---------------------------------------------------------------- chaos
def cmd_chaos(args: argparse.Namespace) -> int:
    from .chaos import FaultSpecError, chaos
    from .st import STSyntaxError

    try:
        code = load_code(args.file)
        rep = chaos(
            code,
            station=args.station,
            faults=args.fault or None,
            scenarios=args.scenario or None,
            fuzz=args.fuzz,
            seed=args.seed,
            task=args.task or "",
            max_seconds=args.time_limit,
        )
    except (FileNotFoundError, FaultSpecError, STSyntaxError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rep.to_dict(), indent=2, default=str))
        return 0 if rep.ok else 1
    print(_c(f"== PLCwright chaos: {rep.program} on {rep.station} ==", "1"))
    print(f"{rep.runs} faulty runs ({rep.fuzz_runs} random multi-fault), seed {rep.seed}, {rep.seconds:.1f} s\n")
    if not rep.baseline_safe:
        print(_c("the program is already unsafe WITHOUT faults - fix these first:", "31;1"))
        for r in rep.baseline:
            for v in r.violations:
                print(f"  {r.scenario}: {v.message}")
        print()
    print(f"  {'fault':44s} {'runs':>4s} {'unsafe':>6s} {'warn':>4s} {'degraded':>8s} {'alarm':>5s}")
    for s in rep.summaries:
        unsafe = _c(f"{s.unsafe_runs:6d}", "31;1") if s.unsafe_runs else f"{s.unsafe_runs:6d}"
        print(
            f"  {s.fault.label[:44]:44s} {s.runs:4d} {unsafe} {s.warnings:4d} {s.degraded_runs:8d} {s.detected_runs:5d}"
        )
    if rep.fuzz_runs:
        print(f"  {'random multi-fault combinations':44s} {rep.fuzz_runs:4d} {rep.fuzz_unsafe:6d}")
    legend = "unsafe = a safety rule broke; degraded = a normal scenario check failed; alarm = fault lamp raised"
    print(_c(f"\n  {legend}", "2"))
    if rep.findings:
        print(_c("\n-- findings --", "1"))
        sev = {"ERROR": "31;1", "WARNING": "33;1"}
        for f in rep.findings:
            print(f"  {_c(f.severity.ljust(7), sev[f.severity])} {f.fault}  [{f.scenario}]")
            print(f"          {f.message}")
            if f.hint:
                print(_c(f"          fix: {f.hint}", "36"))
    print()
    score = f"safety score {rep.score:.0f}%"
    print(_c(score, "32;1" if rep.ok else "31;1") + (" - no unsafe behaviour found" if rep.ok else ""))
    return 0 if rep.ok else 1


# ---------------------------------------------------------------- mcp
def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp import serve_stdio

    serve_stdio()
    return 0


def register(sub: Any) -> None:
    pv = sub.add_parser(
        "prove",
        aliases=["verify"],
        help="formally verify safety properties for ALL input sequences (model checking)",
        description="Explore every reachable state of the program under every input combination and timer "
        "outcome, and prove (or refute with a counterexample) the station's safety rules plus your own.",
    )
    pv.add_argument("file", help=".st file or built-in example id")
    pv.add_argument("--station", default="auto", help=f"station: auto, none, {', '.join(STATIONS)}")
    pv.add_argument("--prop", action="append", metavar="EXPR", help="property, e.g. 'E_STOP -> NOT MOTOR' (repeat)")
    pv.add_argument(
        "--spec",
        action="append",
        metavar="TEXT",
        help="plain-English property, e.g. 'MOTOR and DIVERTER must never be on together'",
    )
    pv.add_argument("--reach", action="append", metavar="EXPR", help="show that EXPR can become TRUE (witness)")
    pv.add_argument("--assume", action="append", metavar="EXPR", help="input assumption, e.g. 'LEVEL_HH -> LEVEL_HIGH'")
    pv.add_argument("--fix", action="append", metavar="NAME=VALUE", help="hold an input at one value")
    pv.add_argument("--domain", action="append", metavar="NAME=V1,V2", help="values to try for a numeric input")
    pv.add_argument("--no-station-props", action="store_true", help="only check --prop/--spec properties")
    pv.add_argument("--max-states", type=int, default=200_000)
    pv.add_argument("--max-depth", type=int, default=500, help="max scans to explore (default 500)")
    pv.add_argument("--time-limit", type=float, default=60.0, help="seconds (default 60)")
    pv.add_argument("--witness", action="store_true", help="print the witness trace for reachability goals")
    pv.add_argument("--json", action="store_true", help="machine-readable JSON output")
    pv.set_defaults(func=cmd_prove)

    ch = sub.add_parser(
        "chaos",
        help="inject field faults (stuck sensors, wire breaks, bounce, jitter, power loss) and check safety",
        description="Re-run the station scenarios with faults injected between the plant and the PLC, judge "
        "safety on the true signals, and explain how to harden the program.",
    )
    ch.add_argument("file", help=".st file or built-in example id")
    ch.add_argument("--station", default="auto", help=f"station: auto, {', '.join(STATIONS)}")
    ch.add_argument(
        "--fault",
        action="append",
        metavar="SPEC",
        help="custom fault instead of the default catalogue: stuck:SIG=1@2s, break:SIG, chatter:SIG=20ms@1s+1s, "
        "delay:SIG=300ms, freeze:SIG@5s, noise:SIG=5, jitter=50ms, blip@3s+200ms (repeat)",
    )
    ch.add_argument("--scenario", action="append", metavar="NAME", help="only these scenarios (repeat)")
    ch.add_argument("--fuzz", type=int, default=0, metavar="N", help="also try N random multi-fault combinations")
    ch.add_argument("--seed", type=int, default=0)
    ch.add_argument("--task", help="task text (helps pick scenario parameters)")
    ch.add_argument("--time-limit", type=float, default=120.0, help="seconds (default 120)")
    ch.add_argument("--json", action="store_true", help="machine-readable JSON output")
    ch.set_defaults(func=cmd_chaos)

    mc = sub.add_parser("mcp", help="run an MCP (Model Context Protocol) server on stdio for AI agents")
    mc.set_defaults(func=cmd_mcp)
