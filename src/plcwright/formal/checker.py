"""Explicit-state model checker for PLC programs (pure Python, no solver needed).

The checker explores **every** reachable state of the program under **every**
combination of input values at every scan. Two timing semantics are available:

* ``abstract`` (default): timers are replaced by automata whose "time has elapsed"
  moment is a free choice (see :mod:`.abstract`). Results hold for *any* timer
  preset and *any* scan time; counterexamples are replayed on the real timed
  interpreter to tell ``confirmed`` from ``possible``.
* ``exact``: the real timers run with a fixed scan time (default 10 ms). Results
  are exact for that scan time and timed properties (``HELD``, ``RESPONDS``) can
  be checked. Timer state stays finite because elapsed time is capped at the preset.

For each property the result is ``proved`` (whole reachable state space explored),
``bounded`` (no violation within the explored depth), ``violated`` (with a shortest
counterexample) or ``error`` (the program crashed).
"""

from __future__ import annotations

import itertools
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from ..st import ast as A
from ..st.interpreter import Interpreter, STRuntimeError
from ..st.parser import INT_TYPES
from ..st.stdlib import TIMER_TYPES, FunctionBlock
from .abstract import ABSTRACT_TIMERS, Oracle
from .props import Evaluator, Property, PropertyError, check_names, monitor_init, names_in

SCALARS = (bool, int, float, str, type(None))
MAX_INPUT_COMBOS = 4096
VIRTUAL_NOW = 1 << 40  # exact mode: every scan happens "now"; timer starts are stored relative to it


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
    confirmed: bool | None = None  # concrete (timed) run reproduced the violation
    replay: list[Step] = field(default_factory=list)  # every concrete scan of that run (t_ms set)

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
    replay: list[Step] = field(default_factory=list)  # concrete timed scans reaching the goal (if reproduced)

    def to_dict(self) -> dict:
        return {
            **self.goal.to_dict(),
            "reachable": self.reachable,
            "witness": [s.to_dict() for s in self.witness],
            "replay": [s.to_dict() for s in self.replay],
        }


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
    mode: str = "abstract"  # abstract | exact
    scan_ms: int = 10
    initial: dict = field(default_factory=dict)  # internal variables overridden at the start

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    def to_dict(self) -> dict:
        return {
            "program": self.program,
            "ok": self.ok,
            "complete": self.complete,
            "stop_reason": self.stop_reason,
            "mode": self.mode,
            "scan_ms": self.scan_ms,
            "states": self.states,
            "transitions": self.transitions,
            "depth": self.depth,
            "seconds": round(self.seconds, 3),
            "inputs": {k: list(v) for k, v in self.inputs.items()},
            "timers": self.timers,
            "assumptions": self.assumptions,
            "initial": self.initial,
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


def _outputs(program: A.Program, interp: Interpreter) -> dict:
    return {
        d.name: interp.vars[d.name]
        for d in program.decls
        if d.section == "VAR_OUTPUT" and not isinstance(interp.vars[d.name], FunctionBlock)
    }


def apply_initial(program: A.Program, interp: Interpreter, initial: dict | None) -> None:
    """Override internal variables at power-up (e.g. a snapshot from the PLC's online view)."""
    decls = {d.name: d for d in program.decls}
    for name, value in (initial or {}).items():
        n = name.upper()
        if n not in decls:
            raise CheckerError(f"--state {name}: not a variable of the program")
        if decls[n].section in ("VAR_INPUT", "VAR_IN_OUT"):
            raise CheckerError(f"--state {name}: inputs are chosen by the checker; use --fix instead")
        if isinstance(interp.vars[n], FunctionBlock):
            raise CheckerError(f"--state {name}: function block instances cannot be set")
        interp.set(n, value)


class ProgramMachine:
    """One program with snapshot/restore, in abstract or exact timing mode."""

    def __init__(
        self,
        program: A.Program,
        mode: str = "abstract",
        oracle: Oracle | None = None,
        scan_ms: int = 10,
        initial: dict | None = None,
    ):
        if mode not in ("abstract", "exact"):
            raise CheckerError(f"unknown timing mode {mode}")
        self.program, self.mode, self.scan_ms = program, mode, scan_ms
        self.oracle = oracle or Oracle()
        self.interp = Interpreter(program)
        self.timers: list[str] = [d.name for d in program.decls if d.type_name in TIMER_TYPES]
        if mode == "abstract":
            for name in self.timers:
                d = next(x for x in program.decls if x.name == name)
                self.interp.vars[name] = ABSTRACT_TIMERS[d.type_name](name, self.oracle)
        apply_initial(program, self.interp, initial)
        self.input_names = [d.name for d in program.decls if d.section in ("VAR_INPUT", "VAR_IN_OUT")]
        self.state_names = [d.name for d in program.decls if d.section not in ("VAR_INPUT", "VAR_IN_OUT")]
        self.fb_names = {n for n in self.state_names if isinstance(self.interp.vars[n], FunctionBlock)}

    # -- state
    def _fb_items(self, fb: FunctionBlock) -> tuple:
        items = []
        for k, v in sorted(fb.__dict__.items()):
            if k in ("oracle", "name", "calls"):
                continue
            if k == "_start" and self.mode == "exact" and v is not None:
                v = min(VIRTUAL_NOW - v, max(int(getattr(fb, "PT", 0)), 0))  # elapsed, capped at the preset
            elif not isinstance(v, SCALARS):
                raise CheckerError(f"function block {type(fb).__name__} has non-scalar state '{k}'; not supported yet")
            items.append((k, v))
        return tuple(items)

    def key(self) -> tuple:
        v = self.interp.vars
        return tuple(self._fb_items(v[n]) if n in self.fb_names else v[n] for n in self.state_names)

    def restore(self, key: tuple) -> None:
        v = self.interp.vars
        for n, item in zip(self.state_names, key):
            if n in self.fb_names:
                fb = v[n]
                for k, x in item:
                    if k == "_start" and self.mode == "exact" and x is not None:
                        x = VIRTUAL_NOW - self.scan_ms - x  # elapsed at the previous scan
                    setattr(fb, k, x)
            else:
                v[n] = item

    # -- stepping
    def set_inputs(self, values: dict) -> None:
        for n in self.input_names:
            if n in values:
                self.interp.set(n, values[n])

    def scan(self) -> None:
        self.interp.scan(VIRTUAL_NOW if self.mode == "exact" else 0)

    def env(self) -> dict:
        return _env(self.interp.vars)

    def outputs(self) -> dict:
        return _outputs(self.program, self.interp)

    def fresh(self) -> ProgramMachine:
        m = ProgramMachine.__new__(ProgramMachine)
        m.__dict__.update(self.__dict__)
        m.interp = Interpreter(self.program)
        if self.mode == "abstract":
            for name in self.timers:
                d = next(x for x in self.program.decls if x.name == name)
                m.interp.vars[name] = ABSTRACT_TIMERS[d.type_name](name, self.oracle)
        return m


class PairMachine:
    """Two programs fed the same inputs in lock-step (the product machine of an equivalence check)."""

    def __init__(self, old: ProgramMachine, new: ProgramMachine):
        self.old, self.new = old, new
        self.oracle = old.oracle
        self.mode, self.scan_ms = old.mode, old.scan_ms
        self.input_names = list(dict.fromkeys(old.input_names + new.input_names))
        self.timers = [f"OLD.{t}" for t in old.timers] + [f"NEW.{t}" for t in new.timers]

    def key(self) -> tuple:
        return (self.old.key(), self.new.key())

    def restore(self, key: tuple) -> None:
        self.old.restore(key[0])
        self.new.restore(key[1])

    def set_inputs(self, values: dict) -> None:
        self.old.set_inputs(values)
        self.new.set_inputs(values)

    def scan(self) -> None:
        self.old.scan()
        self.new.scan()

    def env(self) -> dict:
        shared = {n: self.old.interp.vars.get(n, self.new.interp.vars.get(n)) for n in self.input_names}
        return {**shared, "OLD": SimpleNamespace(**self.old.env()), "NEW": SimpleNamespace(**self.new.env())}

    def outputs(self) -> dict:
        return {
            **{f"OLD.{k}": v for k, v in self.old.outputs().items()},
            **{f"NEW.{k}": v for k, v in self.new.outputs().items()},
        }


Machine = Any  # ProgramMachine | PairMachine


# ---------------------------------------------------------------- exploration core
@dataclass
class Exploration:
    parent: dict
    violations: dict  # id(prop) -> transition
    witnesses: dict  # id(goal) -> transition
    transitions: int
    depth: int
    complete: bool
    stop_reason: str
    seconds: float
    runtime_error: tuple | None
    initial_key: tuple

    def path(self, last: tuple) -> list[tuple]:
        state, combo, choice = last
        steps = [(combo, choice)]
        while self.parent[state] is not None:
            prev_state, c, ch = self.parent[state]
            steps.append((c, ch))
            state = prev_state
        return list(reversed(steps))


def input_combos(names: list[str], doms: dict, assumptions: Sequence[Property]) -> list[tuple]:
    combos_all = list(itertools.product(*(doms[n] for n in names)))
    if len(combos_all) > MAX_INPUT_COMBOS:
        raise CheckerError(
            f"{len(combos_all)} input combinations per scan is too many to enumerate; "
            "fix some inputs (--fix NAME=VALUE) or narrow their domains (--domain NAME=v1,v2)"
        )
    out = []
    for c in combos_all:
        env = dict(zip(names, c))
        ev = Evaluator(env, env, {})
        if all(bool(ev.eval(a.expr)) for a in assumptions):
            out.append(c)
    return out


def explore(
    machine: Machine,
    properties: Sequence[Property],
    goals: Sequence[Property],
    names: list[str],
    combos: list[tuple],
    *,
    max_states: int,
    max_depth: int,
    time_limit_s: float,
    observe: Callable[[dict], None] | None = None,
) -> Exploration:
    oracle = machine.oracle
    monitors = [call for p in [*properties, *goals] for call in p.monitors]
    mon_ids = [id(c) for c in monitors]
    init = (machine.key(), tuple(monitor_init(c) for c in monitors))
    parent: dict[tuple, tuple | None] = {init: None}
    depth_of = {init: 0}
    queue = deque([init])
    pending = {id(p): p for p in properties}
    pending_goals = {id(g): g for g in goals}
    violations: dict[int, tuple] = {}
    witnesses: dict[int, tuple] = {}
    transitions = max_seen = 0
    truncated = False
    runtime_error: tuple | None = None
    started = time.monotonic()
    dt = machine.scan_ms

    while queue and (pending or pending_goals):
        state = queue.popleft()
        d = depth_of[state]
        max_seen = max(max_seen, d)
        if d >= max_depth:
            truncated = True
            continue
        if len(parent) >= max_states or time.monotonic() - started > time_limit_s:
            truncated = True
            break
        machine.restore(state[0])
        prev_env = machine.env()
        prev_mon = dict(zip(mon_ids, state[1]))
        for combo in combos:
            prefix: list[bool] | None = []
            while prefix is not None:
                machine.restore(state[0])
                machine.set_inputs(dict(zip(names, combo)))
                oracle.start(prefix)
                try:
                    machine.scan()
                except STRuntimeError as e:
                    runtime_error = (state, combo, list(prefix), str(e))
                    break
                transitions += 1
                cur_env = machine.env()
                if observe is not None:
                    observe(cur_env)
                ev = Evaluator(cur_env, prev_env, prev_mon, dt)
                choice = [v for _, v in oracle.made]
                for pid, p in list(pending.items()):
                    if not bool(ev.eval(p.expr)):
                        violations[pid] = (state, combo, choice)
                        del pending[pid]
                for gid, g in list(pending_goals.items()):
                    if bool(ev.eval(g.expr)):
                        witnesses[gid] = (state, combo, choice)
                        del pending_goals[gid]
                new = (machine.key(), tuple(ev.new_monitors.get(i) for i in mon_ids))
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
    elif not pending and not pending_goals and not truncated:
        stop_reason = "refuted" if properties else "found"
    else:
        stop_reason = "bounded"
    return Exploration(
        parent,
        violations,
        witnesses,
        transitions,
        max_seen,
        complete,
        stop_reason,
        time.monotonic() - started,
        runtime_error,
        init,
    )


def describe(make: Callable[[], Machine], names: list[str], steps: list[tuple]) -> list[Step]:
    """Re-run a path of (inputs, timer choices) on a fresh machine and record each scan."""
    m = make()
    out = []
    for i, (combo, choice) in enumerate(steps):
        m.set_inputs(dict(zip(names, combo)))
        m.oracle.start(choice)
        t = (i + 1) * m.scan_ms if m.mode == "exact" else None
        if m.mode == "exact":
            m.restore(m.key())  # advance the virtual clock by one scan, exactly as the exploration did
        try:
            m.scan()
        except STRuntimeError:
            out.append(Step(dict(zip(names, combo)), m.oracle.events(), {}, t))
            break
        out.append(Step(dict(zip(names, combo)), m.oracle.events(), m.outputs(), t))
    return out


# ---------------------------------------------------------------- timed (concrete) replay
@dataclass
class _Concrete:
    program: A.Program
    interp: Interpreter
    prefix: str = ""


def timed_replay(
    programs: Sequence[A.Program],
    names: list[str],
    cex: list[Step],
    scan_ms: int,
    judge: Callable[[dict, dict, int], bool],
    initial: dict | None = None,
    prefixes: Sequence[str] = ("",),
) -> tuple[bool, list[Step]]:
    """Run an abstract path on the real timed interpreter(s).

    Scans run every `scan_ms`. Before a scan where the abstract path let a timer elapse,
    the scans in between are filled (first holding the previous inputs, then, if that
    does not reproduce, the next inputs) until that timer's preset has really passed.
    `judge(cur_env, prev_env, t)` returns False when the behaviour of interest shows up.
    Returns (reproduced, every concrete scan)."""
    for fill in ("prev", "next"):
        ok, scans = _replay_once(programs, names, cex, scan_ms, judge, initial, prefixes, fill)
        if ok:
            return True, scans
    return False, scans


def _replay_once(programs, names, cex, scan_ms, judge, initial, prefixes, fill) -> tuple[bool, list[Step]]:
    machines = []
    for prog, pre in zip(programs, prefixes):
        interp = Interpreter(prog)
        apply_initial(prog, interp, initial if len(programs) == 1 else None)
        machines.append(_Concrete(prog, interp, pre))
    scans: list[Step] = []
    t = 0
    prev_inputs: dict = {}

    def env_of() -> dict:
        if len(machines) == 1:
            return _env(machines[0].interp.vars)
        shared = {n: v for m in machines for n, v in m.interp.vars.items() if n in names}
        return {**shared, **{m.prefix: SimpleNamespace(**_env(m.interp.vars)) for m in machines}}

    def outputs() -> dict:
        out: dict = {}
        for m in machines:
            for k, v in _outputs(m.program, m.interp).items():
                out[f"{m.prefix}.{k}" if m.prefix else k] = v
        return out

    def do_scan(inputs: dict, at: int) -> bool:
        prev_env = env_of()
        for m in machines:
            for n, v in inputs.items():
                if n in m.interp.vars and any(d.name == n for d in m.program.decls if d.section == "VAR_INPUT"):
                    m.interp.set(n, v)
        try:
            for m in machines:
                m.interp.scan(at)
        except STRuntimeError:
            scans.append(Step(dict(inputs), [], {}, at))
            return False
        scans.append(Step(dict(inputs), [], outputs(), at))
        return judge(env_of(), prev_env, at)

    for step in cex:
        target = t + scan_ms
        for label in step.timer_events:
            name = label.split(" ", 1)[0]
            pre, _, bare = name.rpartition(".")
            for m in machines:
                if pre and m.prefix != pre:
                    continue
                fb = m.interp.vars.get(bare)
                start = getattr(fb, "_start", None) if fb is not None else None
                if start is not None:
                    target = max(target, start + int(getattr(fb, "PT", 0)))
        target = -(-target // scan_ms) * scan_ms  # stay on the scan grid
        hold = prev_inputs if fill == "prev" else step.inputs
        while t + scan_ms < target:
            t += scan_ms
            if not do_scan(hold, t):
                return True, scans
        t = target
        if not do_scan(step.inputs, t):
            return True, scans
        prev_inputs = step.inputs
    return False, scans


def property_judge(prop: Property, scan_ms: int) -> Callable[[dict, dict, int], bool]:
    mon: dict = {}

    def judge(cur: dict, prev: dict, t: int) -> bool:
        nonlocal mon
        ev = Evaluator(cur, prev, mon, scan_ms)
        try:
            ok = bool(ev.eval(prop.expr))
        except PropertyError:  # pragma: no cover - names were checked up front
            return True
        mon = ev.new_monitors
        return ok

    return judge


def goal_judge(goal: Property, scan_ms: int) -> Callable[[dict, dict, int], bool]:
    """Judge for replays that should *reach* a goal: 'bad' (False) once the goal is TRUE."""
    inner = property_judge(goal, scan_ms)

    def judge(cur: dict, prev: dict, t: int) -> bool:
        return not inner(cur, prev, t)

    return judge


# ---------------------------------------------------------------- the checker
def check(
    program: A.Program,
    properties: Sequence[Property],
    *,
    assumptions: Sequence[Property] = (),
    reach: Sequence[Property] = (),
    domains: dict | None = None,
    fixed: dict | None = None,
    initial: dict | None = None,
    mode: str | None = None,
    max_states: int = 200_000,
    max_depth: int | None = None,
    time_limit_s: float = 60.0,
    scan_ms: int = 10,
    observe: Callable[[dict], None] | None = None,
) -> CheckResult:
    """Exhaustively check `properties` (invariants evaluated after every scan) on `program`."""
    for p in [*properties, *reach]:
        check_names(p, program)
    notes: list[str] = []
    timed = any(p.timed for p in [*properties, *reach])
    if mode is None:
        mode = "exact" if timed else "abstract"
        if timed:
            notes.append(f"timed properties: exact timing with a fixed {scan_ms} ms scan")
    elif mode == "abstract" and timed:
        raise CheckerError("HELD/RESPONDS need real time: use exact timing (--exact)")
    if scan_ms <= 0:
        raise CheckerError("scan time must be positive")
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
    combos = input_combos(names, doms, assumptions)

    if max_depth is None:
        max_depth = auto_depth(mode, scan_ms, [program], [*properties, *reach])

    oracle = Oracle()
    machine = ProgramMachine(program, mode, oracle, scan_ms, initial)

    bool_outs = [d.name for d in program.decls if d.section == "VAR_OUTPUT" and d.type_name == "BOOL"]
    seen_on: set[str] = set()

    def watch(env: dict) -> None:
        for o in bool_outs:
            if env[o]:
                seen_on.add(o)
        if observe is not None:
            observe(env)

    ex = explore(
        machine,
        properties,
        reach,
        names,
        combos,
        max_states=max_states,
        max_depth=max_depth,
        time_limit_s=time_limit_s,
        observe=watch,
    )

    def make() -> ProgramMachine:
        return ProgramMachine(program, mode, oracle, scan_ms, initial)

    results: list[PropertyResult] = []
    for p in properties:
        if ex.runtime_error is not None:
            st, combo, prefix, msg = ex.runtime_error
            cex = describe(make, names, ex.path((st, combo, prefix)))
            results.append(PropertyResult(p, "error", f"runtime error during exploration: {msg}", cex))
        elif id(p) in ex.violations:
            cex = describe(make, names, ex.path(ex.violations[id(p)]))
            detail = f"violated after {len(cex)} scan(s)"
            if mode == "exact":
                confirmed, replay = True, cex
                detail += f" ({cex[-1].t_ms} ms with a {scan_ms} ms scan)" if cex else ""
            else:
                confirmed, replay = timed_replay([program], names, cex, scan_ms, property_judge(p, scan_ms), initial)
                if any(s.timer_events for s in cex):
                    detail += "; " + (
                        "confirmed by timed replay"
                        if confirmed
                        else "depends on timer outcomes (not reproduced by timed replay)"
                    )
            results.append(PropertyResult(p, "violated", detail, cex, confirmed, replay if confirmed else []))
        elif ex.complete:
            results.append(PropertyResult(p, "proved", f"holds in all {len(ex.parent)} reachable states"))
        else:
            results.append(
                PropertyResult(
                    p, "bounded", f"no violation in {len(ex.parent)} states up to {ex.depth} scans (search bounded)"
                )
            )
    reach_results = []
    for g in reach:
        if id(g) in ex.witnesses:
            wit = describe(make, names, ex.path(ex.witnesses[id(g)]))
            if mode == "exact":
                replay = wit
            else:
                ok, scans = timed_replay([program], names, wit, scan_ms, goal_judge(g, scan_ms), initial)
                replay = scans if ok else []
            reach_results.append(ReachResult(g, True, wit, replay))
        else:
            reach_results.append(ReachResult(g, False if ex.complete else None))

    if mode == "abstract" and machine.timers and _uses_elapsed_time(program):
        notes.append(
            "the program reads timer ET values; the checker treats ET as 0 or PT, so ET comparisons are approximate"
        )
    return CheckResult(
        program=program.name,
        results=results,
        reach=reach_results,
        states=len(ex.parent),
        transitions=ex.transitions,
        depth=ex.depth,
        complete=ex.complete,
        seconds=ex.seconds,
        inputs=doms,
        timers=machine.timers,
        assumptions=[a.text for a in assumptions],
        never_on=sorted(set(bool_outs) - seen_on) if ex.complete else [],
        notes=notes,
        stop_reason=ex.stop_reason,
        mode=mode,
        scan_ms=scan_ms,
        initial=dict(initial or {}),
    )


def horizon_ms(programs: Sequence[A.Program], props: Sequence[Property]) -> int:
    """Longest duration in play: timer presets written as literals, and HELD/RESPONDS limits."""
    longest = 0
    for program in programs:
        for s, _, _ in A.walk_stmts(program.body):
            for root in A.stmt_exprs(s):
                for e in A.walk_expr(root):
                    if isinstance(e, A.Literal) and e.type == "TIME":
                        longest = max(longest, int(e.value))
        for d in program.decls:
            if d.init is not None and isinstance(d.init, A.Literal) and d.init.type == "TIME":
                longest = max(longest, int(d.init.value))
    for p in props:
        for call in p.monitors:
            for a in call.args[1:3]:
                if isinstance(a, A.Literal) and isinstance(a.value, int) and not isinstance(a.value, bool):
                    longest = max(longest, a.value)
    return longest


def auto_depth(mode: str, scan_ms: int, programs: Sequence[A.Program], props: Sequence[Property]) -> int:
    """Default scan bound: 500 scans, or (exact mode) enough scans for a few of the longest delays."""
    if mode != "exact":
        return 500
    return max(500, min(50_000, 4 * horizon_ms(programs, props) // scan_ms + 100))


def _uses_elapsed_time(program: A.Program) -> bool:
    for s, _, _ in A.walk_stmts(program.body):
        for root in A.stmt_exprs(s):
            for e in A.walk_expr(root):
                if isinstance(e, A.Member) and e.member == "ET":
                    return True
    return False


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
