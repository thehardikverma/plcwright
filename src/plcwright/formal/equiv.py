"""Equivalence checking: prove that a changed PLC program behaves like the original.

``diff_prove(old_code, new_code)`` runs both programs side by side on the *same*
inputs (the product machine) and checks, after every scan, that every output
they share has the same value. Either the two programs are proved equivalent
over every reachable state, or the checker returns the **shortest** input
sequence that makes them disagree, with both programs' outputs at every scan.

Differences can be allowed explicitly:

* ``ignore=["LAMP"]`` - outputs whose value may change;
* ``allow=["E_STOP"]`` - conditions under which outputs may differ (the check
  for output ``O`` becomes ``(allow) OR OLD.O = NEW.O``). Inputs are written bare,
  internal variables of either side as ``OLD.X`` / ``NEW.X``.

Timing: in ``abstract`` mode timers are free (any preset), and same-named timers
in the two programs elapse at the same moment, so the result means "equivalent
up to timer presets". ``exact`` mode runs the real timers with a fixed scan time
and also compares timing; it is chosen automatically when a shared timer's
preset changed.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ..st import ast as A
from ..st import parse
from ..st.stdlib import TIMER_TYPES
from .abstract import Oracle
from .checker import (
    CheckerError,
    PairMachine,
    ProgramMachine,
    Step,
    auto_depth,
    describe,
    explore,
    input_combos,
    input_domains,
    timed_replay,
)
from .props import Evaluator, Property, PropertyError, names_in, parse_property


@dataclass
class OutputDiff:
    output: str
    trace: list[Step]  # shortest input sequence; outputs keyed OLD.X / NEW.X
    confirmed: bool  # reproduced on the real timed interpreters
    replay: list[Step] = field(default_factory=list)

    @property
    def at(self) -> Step:
        return self.trace[-1]

    def to_dict(self) -> dict:
        last = self.at.outputs
        return {
            "output": self.output,
            "old": last.get(f"OLD.{self.output}"),
            "new": last.get(f"NEW.{self.output}"),
            "scans": len(self.trace),
            "confirmed": self.confirmed,
            "trace": [s.to_dict() for s in self.trace],
            "replay": [s.to_dict() for s in self.replay],
        }


@dataclass
class DiffResult:
    old: str
    new: str
    verdict: str  # equivalent | different | bounded | error
    compared: list[str]
    ignored: list[str]
    allowed: list[str]
    only_old: list[str]
    only_new: list[str]
    differences: list[OutputDiff]
    states: int
    depth: int
    seconds: float
    mode: str
    scan_ms: int
    inputs: dict
    notes: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.verdict in ("equivalent", "bounded")

    def to_dict(self) -> dict:
        return {
            "old": self.old,
            "new": self.new,
            "verdict": self.verdict,
            "ok": self.ok,
            "compared": self.compared,
            "ignored": self.ignored,
            "allowed": self.allowed,
            "only_old": self.only_old,
            "only_new": self.only_new,
            "differences": [d.to_dict() for d in self.differences],
            "states": self.states,
            "depth": self.depth,
            "seconds": round(self.seconds, 3),
            "mode": self.mode,
            "scan_ms": self.scan_ms,
            "inputs": {k: list(v) for k, v in self.inputs.items()},
            "notes": self.notes,
            "error": self.error,
        }


def _outputs(program: A.Program) -> dict[str, str]:
    return {d.name: d.type_name for d in program.decls if d.section == "VAR_OUTPUT" and d.type_name not in TIMER_TYPES}


def timer_presets(program: A.Program) -> dict[str, set]:
    """Preset literals each timer instance is called with (``T1(IN := X, PT := T#2s)``)."""
    out: dict[str, set] = {}
    timers = {d.name for d in program.decls if d.type_name in TIMER_TYPES}
    for s, _, _ in A.walk_stmts(program.body):
        if isinstance(s, A.FBCall) and s.instance in timers:
            pt = s.inputs.get("PT")
            out.setdefault(s.instance, set()).add(pt.value if isinstance(pt, A.Literal) else "?")
    return out


def auto_scan(presets: Sequence[set]) -> int:
    """Coarsest scan time (10-100 ms) that divides every literal timer preset: fewer states, same timing."""
    g = 0
    for values in presets:
        for v in values:
            if isinstance(v, int) and v > 0:
                g = math.gcd(g, v)
    for scan in (100, 50, 20, 10):
        if g and g % scan == 0:
            return scan
    return 10


def _fmt_ms(v: Any) -> str:
    return f"T#{v}ms" if isinstance(v, int) else str(v)


def diff_prove(
    old_code: str,
    new_code: str,
    *,
    ignore: Sequence[str] = (),
    allow: Sequence[str] = (),
    assume: Sequence[str] = (),
    domains: dict | None = None,
    fixed: dict | None = None,
    mode: str | None = None,
    scan_ms: int | None = None,
    max_states: int = 200_000,
    max_depth: int | None = None,
    time_limit_s: float = 60.0,
) -> DiffResult:
    old_p, new_p = parse(old_code), parse(new_code)
    notes: list[str] = []
    outs_old, outs_new = _outputs(old_p), _outputs(new_p)
    ignored = [x.upper() for x in ignore]
    for x in ignored:
        if x not in outs_old and x not in outs_new:
            raise CheckerError(f"--ignore {x}: not an output of either program")
    compared = [o for o in outs_old if o in outs_new and o not in ignored]
    only_old = [o for o in outs_old if o not in outs_new]
    only_new = [o for o in outs_new if o not in outs_old]
    for o in compared:
        if outs_old[o] != outs_new[o]:
            notes.append(f"{o} changed type ({outs_old[o]} -> {outs_new[o]}); values are compared as-is")
    if not compared:
        raise CheckerError("the two programs have no output in common to compare")

    # inputs: the union of both programs; a shared input must have the same domain
    doms = input_domains(old_p, domains)
    for k, v in input_domains(new_p, domains).items():
        doms[k] = sorted(set(doms.get(k, [])) | set(v), key=lambda x: (str(type(x)), x))
    for k, v in (fixed or {}).items():
        if k.upper() not in doms:
            raise CheckerError(f"--fix {k}: not an input of either program")
        doms[k.upper()] = [v]
    names = list(doms)

    assumptions = [parse_property(t, origin="user") for t in assume]
    for a in assumptions:
        if a.monitors or names_in(a) - set(names):
            raise CheckerError(f"assumption '{a.text}' may only use inputs")
    allowed = [parse_property(t, origin="user").text for t in allow]
    allow_expr = " OR ".join(f"({t})" for t in allowed)

    # timers: same-named timers are linked in abstract mode; a changed preset needs exact timing
    pre_old, pre_new = timer_presets(old_p), timer_presets(new_p)
    changed = [t for t in pre_old if t in pre_new and pre_old[t] != pre_new[t]]
    if mode is None:
        mode = "exact" if changed else "abstract"
        for t in changed:
            was = ", ".join(_fmt_ms(v) for v in sorted(pre_old[t], key=str))
            now = ", ".join(_fmt_ms(v) for v in sorted(pre_new[t], key=str))
            notes.append(f"timer {t} preset changed ({was} -> {now}): comparing with exact timing")
    has_timers = bool(pre_old or pre_new)
    if mode == "abstract" and has_timers:
        notes.append(
            "abstract timing: timers may elapse at any moment and same-named timers elapse together, "
            "so 'equivalent' means equivalent for any preset (use --exact to compare timing)"
        )
    if mode == "exact":
        if scan_ms is None:
            scan_ms = auto_scan([*pre_old.values(), *pre_new.values()])
        notes.append(f"exact timing with a fixed {scan_ms} ms scan (inputs change on that grid; set --scan-ms)")
    scan_ms = scan_ms or 10

    props: list[Property] = []
    for o in compared:
        same = f"OLD.{o} = NEW.{o}"
        try:
            props.append(parse_property(f"({allow_expr}) OR {same}" if allow_expr else same, o, "diff"))
        except PropertyError as e:  # pragma: no cover - names come from the declarations
            raise CheckerError(str(e)) from None
    known = set(names) | {"OLD", "NEW"}
    for p in props:
        bad = {n for n in names_in(p) if n not in known}
        if bad:
            raise CheckerError(f"unknown name(s) in --allow: {', '.join(sorted(bad))} (write OLD.X / NEW.X)")

    oracle = Oracle()

    def make() -> PairMachine:
        return PairMachine(ProgramMachine(old_p, mode, oracle, scan_ms), ProgramMachine(new_p, mode, oracle, scan_ms))

    machine = make()
    # an allow-expression may only touch OLD./NEW. variables that exist
    _validate_members(props, machine)
    combos = input_combos(names, doms, assumptions)
    if max_depth is None:
        max_depth = auto_depth(mode, scan_ms, [old_p, new_p], [])
    ex = explore(
        machine,
        props,
        [],
        names,
        combos,
        max_states=max_states,
        max_depth=max_depth,
        time_limit_s=time_limit_s,
    )
    base: dict[str, Any] = {
        "old": old_p.name,
        "new": new_p.name,
        "compared": compared,
        "ignored": ignored,
        "allowed": allowed,
        "only_old": only_old,
        "only_new": only_new,
        "states": len(ex.parent),
        "depth": ex.depth,
        "seconds": ex.seconds,
        "mode": mode,
        "scan_ms": scan_ms,
        "inputs": doms,
        "notes": notes,
    }
    if ex.runtime_error is not None:
        st, combo, prefix, msg = ex.runtime_error
        trace = describe(make, names, ex.path((st, combo, prefix)))
        return DiffResult(verdict="error", differences=[OutputDiff("", trace, True)], error=msg, **base)

    diffs = []
    for p in props:
        if id(p) not in ex.violations:
            continue
        trace = describe(make, names, ex.path(ex.violations[id(p)]))
        if mode == "exact":
            confirmed, replay = True, trace
        else:
            confirmed, replay = timed_replay(
                [old_p, new_p], names, trace, scan_ms, _same_judge(p, scan_ms), prefixes=("OLD", "NEW")
            )
        diffs.append(OutputDiff(p.name, trace, confirmed, replay if confirmed else []))
    diffs.sort(key=lambda d: len(d.trace))
    if diffs:
        verdict = "different"
    elif ex.complete:
        verdict = "equivalent"
    else:
        verdict = "bounded"
    return DiffResult(verdict=verdict, differences=diffs, **base)


def _validate_members(props: Sequence[Property], machine: PairMachine) -> None:
    env = machine.env()
    for p in props:
        for e in A.walk_expr(p.expr):
            if isinstance(e, A.Member) and e.base in ("OLD", "NEW") and not hasattr(env[e.base], e.member):
                raise CheckerError(f"{e.base}.{e.member}: no such variable in the {e.base.lower()} program")


def _same_judge(prop: Property, scan_ms: int):
    def judge(cur: dict, prev: dict, t: int) -> bool:
        return bool(Evaluator(cur, prev, {}, scan_ms).eval(prop.expr))

    return judge
