"""Explicit-state model checker for PLC programs (pure Python, no solver needed).

The checker explores **every** reachable state of the program under **every**
combination of input values at every scan (and every possible timer outcome,
see :mod:`.abstract`). For each property it reports one of:

* ``proved``: the whole reachable state space was explored and the property
  held after every scan; this is a proof for all input sequences and all timer
  presets / scan times;
* ``bounded``: no violation within the explored depth, but the state space was
  too large to finish (typically counters that can count very high);
* ``violated``: a shortest input sequence that breaks the property, replayed on
  the real (timed) interpreter to say whether it is ``confirmed`` or only
  ``possible`` under the timer abstraction.
"""

from __future__ import annotations

import itertools
import time
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from ..st import ast as A
from ..st.interpreter import Interpreter, STRuntimeError
from ..st.parser import INT_TYPES
from ..st.stdlib import TIMER_TYPES, FunctionBlock
from ..st.types import STArray, STStruct
from .abstract import ABSTRACT_TIMERS, Oracle
from .props import Evaluator, Property, PropertyError, check_names, names_in

SCALARS = (bool, int, float, str, type(None))
MAX_INPUT_COMBOS = 4096


class CheckerError(ValueError):
    """The program or the request cannot be model-checked."""


@dataclass
class Step:
    inputs: dict
    timer_events: list[str]
    outputs: dict
    t_ms: int | None = None

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"inputs": self.inputs, "timer_events": self.timer_events, "outputs": self.outputs}
        if self.t_ms is not None:
            d["t_ms"] = self.t_ms
        return d


@dataclass
class PropertyResult:
    prop: Property
    status: str  # proved | bounded | violated | error
    detail: str = ""
    counterexample: list[Step] = field(default_factory=list)
    confirmed: bool | None = None  # concrete replay reproduced the violation
    replay: list[Step] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("proved", "bounded")

    def to_dict(self) -> dict:
        return {
            **self.prop.to_dict(),
            "status": self.status,
            "detail": self.detail,
            "confirmed": self.confirmed,
            "counterexample": [s.to_dict() for s in self.counterexample],
            "replay": [s.to_dict() for s in self.replay],
        }


@dataclass
class ReachResult:
    goal: Property
    reachable: bool | None  # None: not found within the bound
    witness: list[Step] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {**self.goal.to_dict(), "reachable": self.reachable, "witness": [s.to_dict() for s in self.witness]}


@dataclass
class CheckResult:
    program: str
    results: list[PropertyResult]
    reach: list[ReachResult]
    states: int
    transitions: int
    depth: int
    complete: bool
    seconds: float
    inputs: dict  # name -> domain
    timers: list[str]
    assumptions: list[str]
    never_on: list[str]  # BOOL outputs that are never TRUE in any reachable state
    notes: list[str] = field(default_factory=list)
    stop_reason: str = "complete"  # complete | bounded | refuted (every property already violated) | error

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    def to_dict(self) -> dict:
        return {
            "program": self.program,
            "ok": self.ok,
            "complete": self.complete,
            "stop_reason": self.stop_reason,
            "states": self.states,
            "transitions": self.transitions,
            "depth": self.depth,
            "seconds": round(self.seconds, 3),
            "inputs": {k: list(v) for k, v in self.inputs.items()},
            "timers": self.timers,
            "assumptions": self.assumptions,
            "never_on": self.never_on,
            "notes": self.notes,
            "properties": [r.to_dict() for r in self.results],
            "reach": [r.to_dict() for r in self.reach],
        }


# ---------------------------------------------------------------- helpers
def _thresholds(program: A.Program, name: str) -> set:
    """Literal constants the program compares `name` against (to pick a small, representative domain)."""
    out: set = set()
    for s, _, _ in A.walk_stmts(program.body):
        for root in A.stmt_exprs(s):
            for e in A.walk_expr(root):
                if isinstance(e, A.Binary) and e.op in ("=", "<>", "<", ">", "<=", ">="):
                    for a, b in ((e.left, e.right), (e.right, e.left)):
                        if isinstance(a, A.Name) and a.name == name and isinstance(b, A.Literal):
                            if isinstance(b.value, (int, float)) and not isinstance(b.value, bool):
                                out.add(b.value)
    return out


def input_domains(program: A.Program, overrides: dict | None = None) -> dict[str, list]:
    overrides = {k.upper(): v for k, v in (overrides or {}).items()}
    out: dict[str, list] = {}
    for d in program.decls:
        if d.section not in ("VAR_INPUT", "VAR_IN_OUT"):
            continue
        if d.name in overrides:
            out[d.name] = list(overrides[d.name])
        elif d.type_name == "BOOL":
            out[d.name] = [False, True]
        elif d.type_name in INT_TYPES or d.type_name in ("REAL", "LREAL", "TIME"):
            vals: set = {0}
            step = 1 if d.type_name in INT_TYPES or d.type_name == "TIME" else 0.5
            for c in _thresholds(program, d.name):
                vals |= {c - step, c, c + step}
            out[d.name] = sorted(vals)
        else:
            raise CheckerError(f"input {d.name} has type {d.type_name}, which the checker cannot enumerate")
    return out


def _env(values: dict) -> dict:
    """Variable environment for property evaluation (FB instances become plain namespaces)."""
    out = {}
    for k, v in values.items():
        if isinstance(v, FunctionBlock):
            out[k] = SimpleNamespace(**{m: getattr(v, m) for m in v.members()})
        else:
            out[k] = v
    return out


def _freeze(x: Any) -> Any:
    """Hashable copy of a variable value (ARRAY / STRUCT values are mutable objects)."""
    if isinstance(x, STArray):
        return ("ARRAY", tuple(_freeze(e) for e in x.data))
    if isinstance(x, STStruct):
        return ("STRUCT", tuple((k, _freeze(v)) for k, v in x.values.items()))
    return x


def _thaw_into(obj: STArray | STStruct, frozen: tuple) -> None:
    """Write a value captured by :func:`_freeze` back into the live ARRAY / STRUCT object."""
    items = list(enumerate(frozen[1])) if isinstance(obj, STArray) else list(frozen[1])
    store = obj.data if isinstance(obj, STArray) else obj.values
    for k, v in items:
        cur = store[k]
        if isinstance(cur, (STArray, STStruct)):
            _thaw_into(cur, v)
        else:
            store[k] = v


def _fb_items(fb: FunctionBlock) -> tuple:
    items = []
    for k, v in sorted(fb.__dict__.items()):
        if k in ("oracle", "name", "calls"):
            continue
        if not isinstance(v, SCALARS):
            raise CheckerError(f"function block {type(fb).__name__} has non-scalar state '{k}'; not supported yet")
        items.append((k, v))
    return tuple(items)


class _Machine:
    """Interpreter wrapper with timer abstraction and fast snapshot/restore."""

    def __init__(self, program: A.Program, oracle: Oracle | None):
        self.program = program
        self.interp = Interpreter(program)
        self.timers: list[str] = []
        if oracle is not None:
            for d in program.decls:
                if d.type_name in TIMER_TYPES:
                    self.interp.vars[d.name] = ABSTRACT_TIMERS[d.type_name](d.name, oracle)
                    self.timers.append(d.name)
        self.state_names = [d.name for d in program.decls if d.section not in ("VAR_INPUT", "VAR_IN_OUT")]
        self.fb_names = {n for n in self.state_names if isinstance(self.interp.vars[n], FunctionBlock)}

    def key(self) -> tuple:
        v = self.interp.vars
        return tuple(_fb_items(v[n]) if n in self.fb_names else _freeze(v[n]) for n in self.state_names)

    def restore(self, key: tuple) -> None:
        v = self.interp.vars
        for n, item in zip(self.state_names, key):
            if n in self.fb_names:
                fb = v[n]
                for k, x in item:
                    setattr(fb, k, x)
            elif isinstance(v[n], (STArray, STStruct)):
                _thaw_into(v[n], item)
            else:
                v[n] = item

    def outputs(self) -> dict:
        return {
            d.name: self.interp.vars[d.name]
            for d in self.program.decls
            if d.section == "VAR_OUTPUT" and not isinstance(self.interp.vars[d.name], FunctionBlock)
        }


# ---------------------------------------------------------------- the checker
def check(
    program: A.Program,
    properties: Sequence[Property],
    *,
    assumptions: Sequence[Property] = (),
    reach: Sequence[Property] = (),
    domains: dict | None = None,
    fixed: dict | None = None,
    max_states: int = 200_000,
    max_depth: int = 60,
    time_limit_s: float = 60.0,
    scan_ms: int = 10,
) -> CheckResult:
    """Exhaustively check `properties` (invariants evaluated after every scan) on `program`."""
    for p in [*properties, *reach]:
        check_names(p, program)
    input_names = {d.name for d in program.decls if d.section in ("VAR_INPUT", "VAR_IN_OUT")}
    for a in assumptions:
        check_names(a, program)
        if a.monitors or names_in(a) - input_names:
            raise CheckerError(f"assumption '{a.text}' may only use inputs (no history functions)")

    doms = input_domains(program, domains)
    for k, v in (fixed or {}).items():
        if k.upper() not in doms:
            raise CheckerError(f"--fix {k}: not an input of the program")
        doms[k.upper()] = [v]
    names = list(doms)
    combos_all = list(itertools.product(*(doms[n] for n in names)))
    if len(combos_all) > MAX_INPUT_COMBOS:
        raise CheckerError(
            f"{len(combos_all)} input combinations per scan is too many to enumerate; "
            "fix some inputs (--fix NAME=VALUE) or narrow their domains (--domain NAME=v1,v2)"
        )
    combos = []
    for c in combos_all:
        env = dict(zip(names, c))
        ev = Evaluator(env, env, {})
        if all(bool(ev.eval(a.expr)) for a in assumptions):
            combos.append(c)

    oracle = Oracle()
    m = _Machine(program, oracle)
    interp = m.interp
    monitors = [call for p in [*properties, *reach] for call in p.monitors]
    mon_ids = [id(c) for c in monitors]

    bool_outs = [d.name for d in program.decls if d.section == "VAR_OUTPUT" and d.type_name == "BOOL"]
    seen_on: set[str] = set()
    init = (m.key(), tuple(False for _ in mon_ids))
    parent: dict[tuple, tuple | None] = {init: None}
    depth_of = {init: 0}
    queue = deque([init])
    pending = {id(p): p for p in properties}
    violations: dict[int, tuple] = {}  # id(prop) -> (state, inputs, prefix)
    goals = {id(g): g for g in reach}
    witnesses: dict[int, tuple] = {}
    transitions = 0
    max_seen_depth = 0
    truncated = False
    started = time.monotonic()
    notes: list[str] = []
    runtime_error: tuple | None = None

    while queue and (pending or goals):
        state = queue.popleft()
        d = depth_of[state]
        max_seen_depth = max(max_seen_depth, d)
        if d >= max_depth:
            truncated = True
            continue
        if len(parent) >= max_states or time.monotonic() - started > time_limit_s:
            truncated = True
            break
        m.restore(state[0])
        prev_env = _env(interp.vars)
        prev_mon = dict(zip(mon_ids, state[1]))
        for combo in combos:
            prefix: list[bool] | None = []
            while prefix is not None:
                m.restore(state[0])
                for n, v in zip(names, combo):
                    interp.set(n, v)
                oracle.start(prefix)
                try:
                    interp.scan((d + 1) * scan_ms)
                except STRuntimeError as e:
                    runtime_error = (state, combo, list(prefix), str(e))
                    pending.clear()
                    goals.clear()
                    break
                transitions += 1
                cur_env = _env(interp.vars)
                for o in bool_outs:
                    if cur_env[o]:
                        seen_on.add(o)
                ev = Evaluator(cur_env, prev_env, prev_mon)
                choice = [v for _, v in oracle.made]
                for pid, p in list(pending.items()):
                    if not bool(ev.eval(p.expr)):
                        violations[pid] = (state, combo, choice)
                        del pending[pid]
                for gid, g in list(goals.items()):
                    if bool(ev.eval(g.expr)):
                        witnesses[gid] = (state, combo, choice)
                        del goals[gid]
                new = (m.key(), tuple(bool(ev.new_monitors.get(i, False)) for i in mon_ids))
                if new not in parent:
                    parent[new] = (state, combo, choice)
                    depth_of[new] = d + 1
                    queue.append(new)
                prefix = oracle.advance()
            if runtime_error:
                break
        if runtime_error:
            break

    complete = not truncated and runtime_error is None and not queue
    if runtime_error is not None:
        stop_reason = "error"
    elif complete:
        stop_reason = "complete"
    elif not pending and not truncated:
        stop_reason = "refuted"
    else:
        stop_reason = "bounded"
    elapsed = time.monotonic() - started

    def path(last: tuple) -> list[tuple]:
        state, combo, choice = last
        steps = [(combo, choice)]
        while parent[state] is not None:
            prev_state, c, ch = parent[state]  # type: ignore[misc]
            steps.append((c, ch))
            state = prev_state
        return list(reversed(steps))

    def describe(steps: list[tuple]) -> list[Step]:
        mm = _Machine(program, oracle)
        out = []
        for i, (combo, choice) in enumerate(steps):
            for n, v in zip(names, combo):
                mm.interp.set(n, v)
            oracle.start(choice)
            try:
                mm.interp.scan((i + 1) * scan_ms)
            except STRuntimeError:
                out.append(Step(dict(zip(names, combo)), oracle.events(), {}))
                break
            out.append(Step(dict(zip(names, combo)), oracle.events(), mm.outputs()))
        return out

    results: list[PropertyResult] = []
    for p in properties:
        if runtime_error is not None:
            st, combo, prefix, msg = runtime_error
            cex = describe(path((st, combo, prefix)))
            results.append(PropertyResult(p, "error", f"runtime error during exploration: {msg}", cex))
        elif id(p) in violations:
            steps = path(violations[id(p)])
            cex = describe(steps)
            confirmed, replay = replay_concrete(program, p, names, steps, cex, scan_ms)
            timed = any(s.timer_events for s in cex)
            detail = f"violated after {len(cex)} scan(s)"
            if timed:
                detail += "; " + (
                    "confirmed by timed replay"
                    if confirmed
                    else "depends on timer outcomes (not reproduced by timed replay)"
                )
            results.append(PropertyResult(p, "violated", detail, cex, confirmed, replay))
        elif complete:
            results.append(
                PropertyResult(p, "proved", f"holds in all {len(parent)} reachable states (any inputs, any timing)")
            )
        else:
            results.append(
                PropertyResult(
                    p, "bounded", f"no violation in {len(parent)} states up to {max_seen_depth} scans (search bounded)"
                )
            )
    reach_results = []
    for g in reach:
        if id(g) in witnesses:
            reach_results.append(ReachResult(g, True, describe(path(witnesses[id(g)]))))
        else:
            reach_results.append(ReachResult(g, False if complete else None))

    if any(d.type_name in TIMER_TYPES for d in program.decls) and _uses_elapsed_time(program):
        notes.append(
            "the program reads timer ET values; the checker treats ET as 0 or PT, so ET comparisons are approximate"
        )
    never_on = sorted(set(bool_outs) - seen_on) if complete else []
    return CheckResult(
        program=program.name,
        results=results,
        reach=reach_results,
        states=len(parent),
        transitions=transitions,
        depth=max_seen_depth,
        complete=complete,
        seconds=elapsed,
        inputs=doms,
        timers=m.timers,
        assumptions=[a.text for a in assumptions],
        never_on=never_on,
        notes=notes,
        stop_reason=stop_reason,
    )


def _uses_elapsed_time(program: A.Program) -> bool:
    for s, _, _ in A.walk_stmts(program.body):
        for root in A.stmt_exprs(s):
            for e in A.walk_expr(root):
                if isinstance(e, A.Member) and e.member == "ET":
                    return True
    return False


def replay_concrete(
    program: A.Program,
    prop: Property,
    names: list[str],
    steps: Iterable[tuple],
    cex: list[Step],
    scan_ms: int,
) -> tuple[bool, list[Step]]:
    """Re-run an abstract counterexample on the real timed interpreter.

    Scans are `scan_ms` apart, except that before a scan where the abstract
    run let a timer elapse, the clock jumps far enough for that timer's
    preset to really have passed."""
    m = _Machine(program, None)
    interp = m.interp
    t = 0
    mon: dict = {}
    replay: list[Step] = []
    violated = False
    for (combo, _), step in zip(steps, cex):
        prev_env = _env(interp.vars)
        t += scan_ms
        for label in step.timer_events:
            name = label.split(" ", 1)[0]
            fb = interp.vars.get(name)
            start = getattr(fb, "_start", None) if fb is not None else None
            if start is not None:
                t = max(t, start + int(getattr(fb, "PT", 0)))
        for n, v in zip(names, combo):
            interp.set(n, v)
        try:
            interp.scan(t)
        except STRuntimeError:
            return False, replay
        cur_env = _env(interp.vars)
        ev = Evaluator(cur_env, prev_env, mon)
        try:
            ok = bool(ev.eval(prop.expr))
        except PropertyError:  # pragma: no cover - names were checked up front
            return False, replay
        mon = ev.new_monitors
        replay.append(Step(dict(zip(names, combo)), [], m.outputs(), t))
        if not ok:
            violated = True
            break
    return violated, replay


def parse_value(text: str) -> Any:
    t = text.strip().upper()
    if t in ("TRUE", "1", "ON"):
        return True
    if t in ("FALSE", "0", "OFF"):
        return False
    try:
        return int(t)
    except ValueError:
        try:
            return float(t)
        except ValueError:
            raise CheckerError(f"cannot read value '{text}'") from None
