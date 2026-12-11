"""CLI commands from the ideas lab: ``prove`` (model checking), ``diff-prove`` (equivalence), ``why``
(reachability), ``chaos`` (fault injection), ``regress`` (saved regression scenarios) and ``mcp``.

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


def _step_line(i: int, s: Any, j: int | None = None) -> str:
    ev = f"  [{'; '.join(s.timer_events)}]" if s.timer_events else ""
    t = f" t={s.t_ms:>6d} ms" if s.t_ms is not None else ""
    scans = f"scan {i:3d}" if j is None or j == i else f"scans {i}-{j} ({j - i + 1}x)"
    return f"{scans}:{t} inputs {_fmt_values(s.inputs)}{ev}  ->  outputs {_fmt_values(s.outputs)}"


def print_trace(steps: list, indent: str = "          ", limit: int = 40) -> None:
    """Print a trace, collapsing runs of identical scans (a held input while a timer runs)."""
    groups: list[tuple[int, int]] = []
    for i, s in enumerate(steps):
        if groups and not s.timer_events:
            a, _ = groups[-1]
            p = steps[a]
            if not p.timer_events and p.inputs == s.inputs and p.outputs == s.outputs:
                groups[-1] = (a, i)
                continue
        groups.append((i, i))
    shown = groups if len(groups) <= limit else groups[: limit // 2] + [(-1, -1)] + groups[-limit // 2 :]
    for a, b in shown:
        if a < 0:
            print(f"{indent}... {len(groups) - limit} more step(s) ...")
            continue
        line = _step_line(a + 1, steps[a], b + 1)
        if b > a and steps[a].t_ms is not None:
            line = line.replace(f" t={steps[a].t_ms:>6d} ms", f" t={steps[a].t_ms}..{steps[b].t_ms} ms")
        print(indent + line)


def _save(builder: Any, obj: Any, directory: str | None) -> None:
    if not directory:
        return
    from .regress import save

    scns, skipped = builder(obj)
    for scn in scns:
        print(_c(f"saved regression scenario: {save(scn, directory)}", "36"))
    for msg in skipped:
        print(_c(f"not saved: {msg}", "2"))
    if not scns and not skipped:
        print(_c("nothing to save: no violation found", "2"))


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
            initial=_kv(args.state),
            mode="exact" if args.exact else None,
            scan_ms=args.scan_ms,
            max_states=args.max_states,
            max_depth=args.max_depth,
            time_limit_s=args.time_limit,
        )
    except (FileNotFoundError, CheckerError, PropertyError, STSyntaxError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    from .regress import from_check

    if args.json:
        print(json.dumps(res.to_dict(), indent=2, default=str))
        if args.save_scenario:
            from .regress import save

            for scn in from_check(res)[0]:
                save(scn, args.save_scenario)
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
        timing = "any preset, any scan time" if res.mode == "abstract" else f"exact, {res.scan_ms} ms scan"
        print(f"timers   : {', '.join(res.timers)} ({timing})")
    if res.initial:
        print(f"starting : {_fmt_values(res.initial)}")
    if res.assumptions:
        print(f"assuming : {'; '.join(res.assumptions)}")
    print()
    colors = {"proved": "32;1", "bounded": "33;1", "violated": "31;1", "error": "31;1"}
    for r in res.results:
        print(f" {_c(r.status.upper().ljust(8), colors[r.status])} {r.prop.name}")
        print(_c(f"          {r.prop.text}", "2"))
        if r.status in ("violated", "error"):
            print(f"          {r.detail}")
            print_trace(r.counterexample)
            if r.confirmed and r.replay and res.mode == "abstract":
                print(_c(f"          timed replay reproduces it at t = {r.replay[-1].t_ms} ms", "31"))
    for g in res.reach:
        state = {True: "yes", False: "NO (unreachable)", None: "not found within the bound"}[g.reachable]
        extra = f" after {len(g.witness)} scan(s)" if g.reachable else ""
        print(f" {_c('REACH'.ljust(8), '36')} {g.goal.name}: {state}{extra}")
        if g.reachable and args.witness:
            print_trace(g.witness)
    if res.never_on:
        print(_c(f"\nnever ON in any reachable state: {', '.join(res.never_on)} (dead output?)", "33"))
    print()
    if res.ok:
        print(_c("all properties hold", "32;1") + ("" if res.complete else " (bounded)"))
    else:
        print(_c(f"{sum(not r.ok for r in res.results)} property(ies) violated", "31;1"))
    _save(from_check, res, args.save_scenario)
    return 0 if res.ok else 1


# ---------------------------------------------------------------- diff-prove
def cmd_diff_prove(args: argparse.Namespace) -> int:
    from .formal import CheckerError, PropertyError
    from .formal.equiv import diff_prove
    from .regress import from_diff
    from .st import STSyntaxError

    try:
        res = diff_prove(
            load_code(args.old),
            load_code(args.new),
            ignore=args.ignore or [],
            allow=args.allow or [],
            assume=args.assume or [],
            domains=_kv(args.domain, multi=True),
            fixed=_kv(args.fix),
            mode="exact" if args.exact else "abstract" if args.abstract else None,
            scan_ms=args.scan_ms,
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
    print(_c(f"== PLCwright diff-prove: {args.old} ({res.old}) -> {args.new} ({res.new}) ==", "1"))
    for n in res.notes:
        print(_c(f"note: {n}", "2"))
    print(f"compared : {', '.join(res.compared)}")
    if res.ignored:
        print(f"ignored  : {', '.join(res.ignored)}")
    if res.allowed:
        print(f"may differ when: {' OR '.join(res.allowed)}")
    if res.only_old or res.only_new:
        print(f"only in old: {', '.join(res.only_old) or '-'}   only in new: {', '.join(res.only_new) or '-'}")
    print(f"explored {res.states:,} paired states, depth {res.depth} scans, {res.seconds:.2f} s\n")
    if res.verdict == "error":
        print(_c(f"runtime error: {res.error}", "31;1"))
        print_trace(res.differences[0].trace)
        return 1
    for d in res.differences:
        last = d.at.outputs
        when = f" at t = {d.at.t_ms} ms" if d.at.t_ms is not None else ""
        if d.replay and res.mode == "abstract":
            when = f" (real timers: t = {d.replay[-1].t_ms} ms)"
        old_v, new_v = last.get(f"OLD.{d.output}"), last.get(f"NEW.{d.output}")
        print(
            f" {_c('DIFFERS', '31;1')}  {d.output}: old = {old_v}, new = {new_v} after {len(d.trace)} scan(s){when}"
            + ("" if d.confirmed else " (depends on timer outcomes; not reproduced with real timers)")
        )
        print_trace(d.trace)
    print()
    if res.verdict == "equivalent":
        print(
            _c("EQUIVALENT", "32;1") + f" - every compared output is identical in all {res.states:,} reachable states"
        )
    elif res.verdict == "bounded":
        print(_c("no difference found", "33;1") + " within the search bound (not a proof)")
    else:
        print(_c(f"{len(res.differences)} output(s) behave differently", "31;1"))
    _save(from_diff, res, args.save_scenario)
    return 0 if res.ok else 1


# ---------------------------------------------------------------- why
def cmd_why(args: argparse.Namespace) -> int:
    from .formal import CheckerError, PropertyError
    from .formal.why import why_not
    from .regress import from_why
    from .st import STSyntaxError

    try:
        res = why_not(
            load_code(args.file),
            args.target,
            initial=_kv(args.state),
            fixed=_kv(args.fix),
            domains=_kv(args.domain, multi=True),
            assume=args.assume or [],
            mode="exact" if args.exact else None,
            scan_ms=args.scan_ms,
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
    print(_c(f"== PLCwright why: {res.target} in {res.program} ==", "1"))
    for n in res.notes:
        print(_c(f"note: {n}", "2"))
    if res.initial or res.fixed:
        print(f"starting from: {_fmt_values(res.initial) if res.initial else 'power-up'}", end="")
        print(f"; held: {', '.join(f'{k}={v}' for k, v in res.fixed.items())}" if res.fixed else "")
    print(f"explored {res.states:,} states, depth {res.depth} scans, {res.seconds:.2f} s\n")
    if res.verdict == "reachable":
        at = res.reached_at_ms
        t = f" at t = {at / 1000:g} s" if at is not None else ""
        print(_c(f"{res.target} can turn ON", "32;1") + f" - shortest way: {len(res.witness)} scan(s){t}")
        print_trace(res.witness, indent="  ")
    elif res.verdict == "error":
        print(_c(res.error, "31;1"))
    else:
        if res.verdict == "impossible":
            print(_c(f"{res.target} can NEVER turn ON", "31;1") + f" (proved over all {res.states:,} reachable states)")
        else:
            print(_c(f"{res.target} did not turn ON", "33;1") + " within the search bound (not a proof)")
        if res.blockers:
            print("\nblocked by (conditions on the way to it that never change):")
            for b in res.blockers:
                state = "never TRUE" if not b.ever_true else "always TRUE"
                print(f"  line {b.line:3d}: {_c(b.text, '1')} is {state}  (in the logic of {b.writes})")
        elif res.verdict == "impossible":
            print("\nevery condition on the way can change, but never all at once: the parts of the")
            print("target exclude each other (e.g. an interlock or a mode that switches it off).")
    _save(from_why, res, args.save_scenario)
    return 0 if res.ok else 1


# ---------------------------------------------------------------- regress
def cmd_regress(args: argparse.Namespace) -> int:
    from .regress import RegressionError, regress
    from .st import STSyntaxError

    try:
        results = regress(load_code(args.file), args.paths)
    except (FileNotFoundError, RegressionError, STSyntaxError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2))
        return 0 if all(r.passed for r in results) else 1
    if not results:
        print("no scenario files found")
        return 2
    for r in results:
        mark = _c("PASS", "32;1") if r.passed else _c("FAIL", "31;1")
        print(f" {mark}  {Path(r.path).name}  [{r.kind}] {r.message}")
    failed = sum(not r.passed for r in results)
    print()
    print(
        _c(f"{failed} of {len(results)} scenario(s) failed", "31;1")
        if failed
        else _c(f"all {len(results)} scenario(s) pass", "32;1")
    )
    return 1 if failed else 0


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
    from .regress import from_chaos

    _save(from_chaos, rep, args.save_scenario)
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
    pv.add_argument("--state", action="append", metavar="NAME=VALUE", help="start with an internal variable set")
    pv.add_argument("--exact", action="store_true", help="exact timing with a fixed scan (auto for timed specs)")
    pv.add_argument("--scan-ms", type=int, default=10, help="scan time for exact timing and replays (default 10)")
    pv.add_argument("--no-station-props", action="store_true", help="only check --prop/--spec properties")
    pv.add_argument("--max-states", type=int, default=200_000)
    pv.add_argument("--max-depth", type=int, help="max scans to explore (default: 500, more for long timed specs)")
    pv.add_argument("--time-limit", type=float, default=60.0, help="seconds (default 60)")
    pv.add_argument("--witness", action="store_true", help="print the witness trace for reachability goals")
    pv.add_argument("--json", action="store_true", help="machine-readable JSON output")
    _save_arg(pv)
    pv.set_defaults(func=cmd_prove)

    df = sub.add_parser(
        "diff-prove",
        aliases=["equiv"],
        help="prove a changed program behaves like the original, or show the shortest input sequence that differs",
        description="Run OLD and NEW side by side on the same inputs and prove that every shared output is "
        "identical in every reachable state, or print the shortest input sequence where they disagree.",
    )
    df.add_argument("old", help="original .st file or example id")
    df.add_argument("new", help="changed .st file or example id")
    df.add_argument("--ignore", action="append", metavar="OUTPUT", help="output allowed to change (repeat)")
    df.add_argument(
        "--allow",
        action="append",
        metavar="EXPR",
        help="outputs may differ while EXPR is TRUE, e.g. 'E_STOP' or 'OLD.Paused' (repeat)",
    )
    _search_args(df)
    df.add_argument("--abstract", action="store_true", help="never switch to exact timing (equivalent for any preset)")
    df.add_argument("--scan-ms", type=int, help="scan time for exact timing (default: from the timer presets)")
    df.add_argument("--json", action="store_true", help="machine-readable JSON output")
    _save_arg(df)
    df.set_defaults(func=cmd_diff_prove)

    wy = sub.add_parser(
        "why",
        aliases=["why-not"],
        help="why won't it run? shortest input sequence that turns an output ON, or proof that nothing can",
        description="Search every reachable state for one where TARGET (an output or any condition) is TRUE. "
        "Prints the shortest input sequence, or proves it impossible and lists the conditions that block it.",
    )
    wy.add_argument("file", help=".st file or built-in example id")
    wy.add_argument("target", help="output name or condition, e.g. MOTOR or 'MOTOR AND NOT ALARM'")
    wy.add_argument("--state", action="append", metavar="NAME=VALUE", help="start with an internal variable set")
    _search_args(wy)
    wy.add_argument("--scan-ms", type=int, default=10, help="scan time for exact timing and replays (default 10)")
    wy.add_argument("--json", action="store_true", help="machine-readable JSON output")
    _save_arg(wy)
    wy.set_defaults(func=cmd_why)

    rg = sub.add_parser(
        "regress",
        help="replay saved regression scenarios (from --save-scenario) on a program: PASS/FAIL per file",
    )
    rg.add_argument("file", help=".st file or built-in example id")
    rg.add_argument("paths", nargs="+", help="scenario .json files or directories of them")
    rg.add_argument("--json", action="store_true", help="machine-readable JSON output")
    rg.set_defaults(func=cmd_regress)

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
    _save_arg(ch)
    ch.set_defaults(func=cmd_chaos)

    mc = sub.add_parser("mcp", help="run an MCP (Model Context Protocol) server on stdio for AI agents")
    mc.set_defaults(func=cmd_mcp)


def _search_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--assume", action="append", metavar="EXPR", help="input assumption, e.g. 'LEVEL_HH -> LEVEL_HIGH'")
    p.add_argument("--fix", action="append", metavar="NAME=VALUE", help="hold an input at one value (repeat)")
    p.add_argument("--domain", action="append", metavar="NAME=V1,V2", help="values to try for a numeric input")
    p.add_argument("--exact", action="store_true", help="exact timing with a fixed scan time")
    p.add_argument("--max-states", type=int, default=200_000)
    p.add_argument("--max-depth", type=int, help="max scans to explore (default: 500, more for long timers)")
    p.add_argument("--time-limit", type=float, default=60.0, help="seconds (default 60)")


def _save_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--save-scenario",
        metavar="DIR",
        help="save each finding as a regression scenario in DIR (replay with 'plcwright regress')",
    )
