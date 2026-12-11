""" "Why won't it run?" - the shortest input sequence that turns an output on, or a proof that nothing can.

``why_not(code, "MOTOR")`` explores every reachable state (as :func:`plcwright.formal.prove`
does) looking for a state where the target is TRUE:

* **reachable** - the shortest input sequence that gets there, replayed on the real timed
  interpreter so you also get *when* it happens ("MOTOR turns ON at t = 2.01 s");
* **impossible** - every reachable state was explored and the target is never TRUE. The
  checker then lists the **blockers**: conditions on the paths that write the target which
  were never TRUE (or never FALSE) in any reachable state, with their line numbers. That
  is usually the latch that never sets, the interlock that never clears, or the timer
  that never starts;
* **unknown** - not found within the search bound.

Starting conditions can be given as ``initial`` (internal variables, e.g. an alarm
latch read from the PLC's online view) and ``fixed`` (inputs held at one value, e.g. a
sensor that is stuck on site).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field

from ..st import ast as A
from ..st import parse
from .checker import CheckerError, Step, check
from .props import Evaluator, PropertyError, parse_property

MAX_ATOMS = 60
MAX_LEVELS = 5


def expr_text(e: A.Expr) -> str:
    """Compact ST text of an expression (for messages)."""
    if isinstance(e, A.Literal):
        if e.type == "BOOL":
            return "TRUE" if e.value else "FALSE"
        if e.type == "TIME":
            return f"T#{e.value}ms"
        return repr(e.value) if isinstance(e.value, str) else str(e.value)
    if isinstance(e, A.Name):
        return e.name
    if isinstance(e, A.Member):
        return f"{e.base}.{e.member}"
    if isinstance(e, A.Unary):
        inner = expr_text(e.operand)
        if isinstance(e.operand, A.Binary):
            inner = f"({inner})"
        return f"NOT {inner}" if e.op == "NOT" else f"{e.op}{inner}"
    if isinstance(e, A.Binary):

        def side(x: A.Expr) -> str:
            t = expr_text(x)
            return f"({t})" if isinstance(x, A.Binary) and x.op != e.op else t

        return f"{side(e.left)} {e.op} {side(e.right)}"
    if isinstance(e, A.Call):
        args = [expr_text(a) for a in e.args] + [f"{k} := {expr_text(v)}" for k, v in e.named.items()]
        return f"{e.func}({', '.join(args)})"
    return "?"  # pragma: no cover


def _atoms(e: A.Expr | None) -> list[A.Expr]:
    """Boolean leaves of a condition: names, members and comparisons (looking through AND/OR/NOT)."""
    if e is None:
        return []
    if isinstance(e, A.Unary) and e.op == "NOT":
        return _atoms(e.operand)
    if isinstance(e, A.Binary) and e.op in ("AND", "OR", "XOR"):
        return _atoms(e.left) + _atoms(e.right)
    if isinstance(e, (A.Name, A.Member)):
        return [e]
    if isinstance(e, A.Binary) and e.op in ("=", "<>", "<", ">", "<=", ">="):
        return [e]
    return []


def _refs(e: A.Expr) -> set[str]:
    out = set()
    for x in A.walk_expr(e):
        if isinstance(x, A.Name):
            out.add(x.name)
        elif isinstance(x, A.Member):
            out.add(x.base)
    return out


def _guards(parents: tuple) -> list[A.Expr]:
    out = []
    for container, idx in parents:
        if isinstance(container, A.If):
            branches = container.branches if idx < 0 else container.branches[: idx + 1]
            out += [cond for cond, _ in branches]
        elif isinstance(container, A.While):
            out.append(container.cond)
    return out


@dataclass
class Condition:
    text: str
    line: int
    writes: str  # the variable / FB instance whose assignment this condition is on
    level: int  # 0 = writes the target directly, 1 = one variable removed, ...
    expr: A.Expr = field(repr=False, compare=False, default=None)  # type: ignore[assignment]
    ever_true: bool = False
    ever_false: bool = False

    def to_dict(self) -> dict:
        return {
            "condition": self.text,
            "line": self.line,
            "writes": self.writes,
            "level": self.level,
            "ever_true": self.ever_true,
            "ever_false": self.ever_false,
        }


def conditions_for(program: A.Program, targets: set[str], fixed: Sequence[str] = ()) -> list[Condition]:
    """Conditions on every assignment/FB call that (transitively) feeds the target variables."""
    writers: dict[str, list[tuple[A.Stmt, tuple]]] = {}
    for s, _, parents in A.walk_stmts(program.body):
        if isinstance(s, A.Assign):
            writers.setdefault(s.target.name, []).append((s, parents))
        elif isinstance(s, A.FBCall):
            writers.setdefault(s.instance, []).append((s, parents))
            for t in s.outputs.values():
                writers.setdefault(t.name, []).append((s, parents))
    inputs = {d.name for d in program.decls if d.section in ("VAR_INPUT", "VAR_IN_OUT")}
    free = inputs - {f.upper() for f in fixed}
    out: list[Condition] = []
    seen_atoms: set[tuple[str, int]] = set()
    seen_vars: set[str] = set()
    queue = deque((t, 0) for t in sorted(targets))
    while queue and len(out) < MAX_ATOMS:
        var, level = queue.popleft()
        if var in seen_vars or level > MAX_LEVELS:
            continue
        seen_vars.add(var)
        for s, parents in writers.get(var, []):
            exprs = _guards(parents)
            if isinstance(s, A.Assign):
                exprs.append(s.value)
            elif isinstance(s, A.FBCall):
                exprs += list(s.inputs.values())
            for root in exprs:
                for atom in _atoms(root):
                    key = (expr_text(atom), atom.line)
                    if key in seen_atoms:
                        continue
                    seen_atoms.add(key)
                    refs = _refs(atom)
                    if refs and refs <= free:
                        continue  # a free input can always be either value
                    out.append(Condition(key[0], atom.line, var, level, atom))
                    for r in refs - inputs:
                        queue.append((r, level + 1))
    return out


@dataclass
class WhyResult:
    program: str
    target: str
    verdict: str  # reachable | impossible | unknown | error
    witness: list[Step]
    replay: list[Step]
    blockers: list[Condition]
    conditions: list[Condition]
    states: int
    depth: int
    seconds: float
    mode: str
    scan_ms: int
    initial: dict
    fixed: dict
    notes: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def reached_at_ms(self) -> int | None:
        scans = self.replay or (self.witness if self.mode == "exact" else [])
        return scans[-1].t_ms if scans and scans[-1].t_ms is not None else None

    @property
    def ok(self) -> bool:
        return self.verdict == "reachable"

    def to_dict(self) -> dict:
        return {
            "program": self.program,
            "target": self.target,
            "verdict": self.verdict,
            "reached_at_ms": self.reached_at_ms,
            "witness": [s.to_dict() for s in self.witness],
            "replay": [s.to_dict() for s in self.replay],
            "blockers": [b.to_dict() for b in self.blockers],
            "states": self.states,
            "depth": self.depth,
            "seconds": round(self.seconds, 3),
            "mode": self.mode,
            "scan_ms": self.scan_ms,
            "initial": self.initial,
            "fixed": self.fixed,
            "notes": self.notes,
            "error": self.error,
        }


def why_not(
    code: str,
    target: str,
    *,
    initial: dict | None = None,
    fixed: dict | None = None,
    domains: dict | None = None,
    assume: Sequence[str] = (),
    mode: str | None = None,
    scan_ms: int = 10,
    max_states: int = 200_000,
    max_depth: int | None = None,
    time_limit_s: float = 60.0,
) -> WhyResult:
    """Find the shortest way to make `target` (an output name or any boolean expression) TRUE."""
    program = parse(code)
    try:
        goal = parse_property(target, origin="user")
    except PropertyError as e:
        raise CheckerError(str(e)) from None
    if goal.monitors:
        raise CheckerError("the target must be a plain condition (no EVER/SINCE/HELD/RESPONDS)")
    targets = _refs(goal.expr)
    conds = conditions_for(program, targets, list(fixed or {}))

    def observe(env: dict) -> None:
        ev = Evaluator(env, env, {})
        for c in conds:
            if c.ever_true and c.ever_false:
                continue
            try:
                v = ev.eval(c.expr)
            except (PropertyError, AttributeError, KeyError, TypeError, ZeroDivisionError):
                continue
            if isinstance(v, bool):
                if v:
                    c.ever_true = True
                else:
                    c.ever_false = True

    assumptions = [parse_property(t, origin="user") for t in assume]
    res = check(
        program,
        [],
        assumptions=assumptions,
        reach=[goal],
        domains=domains,
        fixed=fixed,
        initial=initial,
        mode=mode,
        scan_ms=scan_ms,
        max_states=max_states,
        max_depth=max_depth,
        time_limit_s=time_limit_s,
        observe=observe,
    )
    r = res.reach[0]
    verdict = {True: "reachable", False: "impossible", None: "unknown"}[r.reachable]
    error = ""
    if res.stop_reason == "error":
        verdict, error = "error", "the program hit a runtime error during the search"
    blockers = []
    if verdict != "reachable":
        blockers = [c for c in conds if (c.ever_true != c.ever_false)]
    return WhyResult(
        program=program.name,
        target=goal.text,
        verdict=verdict,
        witness=r.witness,
        replay=r.replay,
        blockers=blockers,
        conditions=conds,
        states=res.states,
        depth=res.depth,
        seconds=res.seconds,
        mode=res.mode,
        scan_ms=res.scan_ms,
        initial=dict(initial or {}),
        fixed=dict(fixed or {}),
        notes=res.notes,
        error=error,
    )
