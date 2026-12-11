"""Safety lint: static rules on the AST plus dynamic probes that execute the
program in the interpreter with randomised inputs.

This is an *engineering aid*, not a certified safety tool. Real machine
safety (EN ISO 13849, IEC 62061) needs hardwired/safety-rated e-stop
circuits and review by a qualified engineer."""

from __future__ import annotations

import random
import re
from dataclasses import asdict, dataclass
from typing import Any

from ..st import ast as A
from ..st.interpreter import Interpreter, STRuntimeError
from ..st.stdlib import TIMER_TYPES
from ..stations.base import Binding, Station

SCAN = 10


@dataclass
class Finding:
    rule: str
    severity: str  # ERROR | WARNING | INFO
    message: str
    lines: list
    hint: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


RULES = {
    "SAF001": "Emergency stop input is missing",
    "SAF002": "Emergency stop does not de-energise every actuator in the same scan",
    "SAF003": "Output written in several places (double coil / conflicting branches)",
    "SAF004": "Latched output or state has no reset path",
    "SAF005": "Self-holding (seal-in) circuit without a stop condition",
    "SAF006": "Timer problems: never called, called conditionally, constant IN, called twice, zero preset",
    "SAF007": "Output energised at power-up without an operator command",
    "SAF008": "START is not overridden by STOP (start-dominant)",
    "SAF009": "Program writes to a physical input",
    "SAF010": "Interlocked outputs can be ON at the same time",
    "SAF011": "Unbounded loop in scan cycle (WHILE/REPEAT)",
    "SAF012": "Input declared but never used",
    "SAF013": "Program does not match the station I/O contract",
    "SAF014": "Runtime error while probing the program",
    "SAF015": "Machine restarts automatically after the emergency stop is released",
}


STD_FB_TYPES = (*TIMER_TYPES, "CTU", "CTD", "CTUD", "R_TRIG", "F_TRIG", "SR", "RS")


def _in_out_params(prog: A.Program, pou_name: str | None) -> set[str]:
    """VAR_IN_OUT parameter names of a user FUNCTION / FUNCTION_BLOCK type (empty for anything else)."""
    if not pou_name:
        return set()
    pou = prog.functions.get(pou_name) or prog.function_blocks.get(pou_name)
    return {d.name for d in pou.decls if d.section == "VAR_IN_OUT"} if pou else set()


def _writes(prog: A.Program, pou: A.POU):
    """Yield (target, stmt, parents, value) for every write in a POU body.

    Covers assignments, `=>` output bindings of FB and function calls, variables
    passed to VAR_IN_OUT parameters (the callee can change them) and FOR
    variables. `value` is the assigned expression for plain assignments, else None."""
    decls = {d.name: d for d in pou.decls}
    for s, _, parents in A.walk_stmts(pou.body):
        if isinstance(s, A.Assign):
            yield s.target, s, parents, s.value
        elif isinstance(s, A.For):
            yield A.Target(s.var), s, parents, None
        if isinstance(s, A.FBCall):
            for t in s.outputs.values():
                yield t, s, parents, None
            d = decls.get(s.instance)
            callee = d.type_name if d else s.instance  # a FUNCTION called as a statement
            for k, v in s.inputs.items():
                if k in _in_out_params(prog, callee) and A.root_name(v):
                    yield A.Target(A.root_name(v) or ""), s, parents, None
        for e in A.stmt_exprs(s):
            for x in A.walk_expr(e):
                if isinstance(x, A.Call):
                    for t in x.outputs.values():
                        yield t, s, parents, None
                    params = _in_out_params(prog, x.func)
                    for k, v in x.named.items():
                        if k in params and A.root_name(v):
                            yield A.Target(A.root_name(v) or ""), s, parents, None


def _assign_lines(prog: A.Program, name: str) -> list[int]:
    return sorted({s.line for t, s, _, _ in _writes(prog, prog) if t.name == name and t.whole})


def _names_in(e) -> set:
    out = set()
    for x in A.walk_expr(e):
        if isinstance(x, A.Name):
            out.add(x.name)
        elif isinstance(x, A.Member):
            out.add(x.base)
    return out


def _cond_mentions(parents, names: set) -> bool:
    for container, idx in parents:
        if isinstance(container, A.If):
            conds = [c for c, _ in container.branches[: (idx + 1 if idx >= 0 else len(container.branches))]]
            if any(_names_in(c) & names for c in conds):
                return True
    return False


class Linter:
    def __init__(self, prog: A.Program, station: Station | None, binding: Binding | None):
        self.prog = prog
        self.station = station
        self.binding = binding or Binding()
        self.findings: list[Finding] = []
        self.decls = {d.name: d for d in prog.decls}
        self.outputs = [d.name for d in prog.decls if d.section == "VAR_OUTPUT" and d.type_name == "BOOL"]
        self.inputs = [d.name for d in prog.decls if d.section == "VAR_INPUT"]
        self.estop_var = self.binding.var(station.estop) if station and station.estop else None
        self.estop_inverted = bool(station and station.estop in self.binding.inverted)
        if self.estop_var is None:
            for n in self.inputs:
                if "ESTOP" in n.replace("_", "") or "EMERGENCY" in n:
                    self.estop_var = n
                    self.estop_inverted = n.endswith("_OK") or n.endswith("_NC")
                    break

    def add(self, rule, sev, msg, lines=(), hint=""):
        self.findings.append(Finding(rule, sev, msg, sorted(set(lines)), hint))

    # ----------------------------------------------------------- run all
    def run(self) -> list[Finding]:
        self.check_contract()
        self.check_estop_present()
        self.check_input_writes()
        self.check_initial_values()
        self.check_multi_write()
        self.check_latches()
        self.check_seal_in()
        self.check_timers()
        self.check_loops()
        self.check_unused_inputs()
        try:
            self.probe_estop()
            self.probe_startup()
            self.probe_stop_dominance()
            self.probe_interlocks()
        except STRuntimeError as e:
            self.add(
                "SAF014",
                "ERROR",
                f"runtime error while probing: {e.msg}",
                [e.line] if e.line else [],
                "Check divisions, loop bounds and that every variable you read is declared.",
            )
        names: dict[str, str] = {}
        for pou in reversed(self.prog.pous()):  # PROGRAM names win over same-named FB locals
            if pou.display and pou.display != pou.name:
                names.setdefault(pou.name, pou.display)
            for d in pou.decls:
                if d.display and d.display != d.name:
                    names.setdefault(d.name, d.display)
        if names:
            alts = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
            pat = re.compile(r"(?<![#\w])(" + alts + r")\b")
            for f in self.findings:
                f.message = pat.sub(lambda m: names[m.group(1)], f.message)
                f.hint = pat.sub(lambda m: names[m.group(1)], f.hint)
        order = {"ERROR": 0, "WARNING": 1, "INFO": 2}
        self.findings.sort(key=lambda f: (order[f.severity], f.lines[0] if f.lines else 0))
        return self.findings

    # ----------------------------------------------------------- static rules
    def check_contract(self):
        if not self.station:
            return
        for n in self.binding.unknown_inputs:
            d = self.decls[n]
            self.add(
                "SAF013",
                "WARNING",
                f"input {n} is not part of the {self.station.title} I/O contract, so the simulator never drives it",
                [d.line],
                f"Use one of: {', '.join(s.name for s in self.station.inputs)}",
            )
        for n in self.binding.unknown_outputs:
            d = self.decls[n]
            self.add("SAF013", "INFO", f"output {n} is not wired to anything in the {self.station.title}", [d.line])

    def check_estop_present(self):
        if self.station and not self.station.estop:
            return
        if self.estop_var is None and self.outputs:
            name = self.station.estop if self.station else "E_STOP"
            self.add(
                "SAF001",
                "ERROR",
                f"no emergency stop input ({name}) declared",
                [self.prog.line],
                f"Add `{name} : BOOL;` to VAR_INPUT and force every actuator OFF while it is TRUE.",
            )

    def check_input_writes(self):
        seen = set()
        for t, s, _, _ in _writes(self.prog, self.prog):
            if t.name in self.inputs and (t.name, s.line) not in seen:
                seen.add((t.name, s.line))
                self.add(
                    "SAF009",
                    "ERROR",
                    f"program writes to input {t.key}: inputs come from field devices and are overwritten every scan",
                    [s.line],
                    "Copy it into an internal VAR instead.",
                )

    def check_initial_values(self):
        for d in self.prog.decls:
            if (
                d.section == "VAR_OUTPUT"
                and d.type_name == "BOOL"
                and isinstance(d.init, A.Literal)
                and d.init.value is True
            ):
                self.add(
                    "SAF007",
                    "ERROR",
                    f"output {d.name} is initialised to TRUE, so it switches on at power-up",
                    [d.line],
                    "Outputs must start FALSE; switch them on from operator commands.",
                )

    def _is_override(self, s: A.Assign, parents) -> bool:
        """`X := FALSE` guarded by e-stop / stop / fault conditions is a safe override."""
        if not (isinstance(s.value, A.Literal) and s.value.value is False):
            return False
        guards = {self.estop_var} if self.estop_var else set()
        if self.station:
            for sig in (self.station.stop, "OVERLOAD", "LEVEL_HH", "FAULT"):
                v = self.binding.var(sig) if sig else None
                if v:
                    guards.add(v)
        return bool(guards) and _cond_mentions(parents, guards)

    def check_multi_write(self):
        writes: dict[str, list] = {}
        for t, s, parents, _ in _writes(self.prog, self.prog):
            if t.whole and t.name in self.outputs:
                writes.setdefault(t.name, []).append((s, parents))
        for name, ws in writes.items():
            relevant = [(s, p) for s, p in ws if not (isinstance(s, A.Assign) and self._is_override(s, p))]
            if len(relevant) <= 1:
                continue
            # Writes in different branches of ONE IF/CASE are mutually exclusive -> fine
            containers = {id(p[-1][0]) if p else None for _, p in relevant}
            branches = [(id(p[-1][0]), p[-1][1]) if p else (None, None) for _, p in relevant]
            exclusive = len(containers) == 1 and None not in containers and len(set(branches)) == len(branches)
            if exclusive:
                continue
            values = {
                repr(s.value.value) if isinstance(s, A.Assign) and isinstance(s.value, A.Literal) else "expr"
                for s, _ in relevant
            }
            conflicting = len(values) > 1 or "expr" in values
            self.add(
                "SAF003",
                "WARNING" if conflicting else "INFO",
                f"output {name} is written in {len(relevant)} places; the last write in the scan wins, "
                "which hides logic and makes faults hard to find",
                [s.line for s, _ in relevant],
                "Compute internal BOOL flags, then assign each output exactly once at the end of the program.",
            )

    def _logic_pous(self) -> list[A.POU]:
        """The PROGRAM plus every FUNCTION_BLOCK: the bodies that keep state between scans."""
        return [self.prog, *self.prog.function_blocks.values()]

    @staticmethod
    def _where(pou: A.POU) -> str:
        return "" if pou.kind == "PROGRAM" else f" (in FUNCTION_BLOCK {pou.name})"

    def check_latches(self):
        for pou in self._logic_pous():
            decls = {d.name: d for d in pou.decls}
            sets: dict[str, list] = {}
            cleared: set[str] = set()
            for t, s, _, value in _writes(self.prog, pou):
                d = decls.get(t.name)
                if not t.whole or not d or d.type_name != "BOOL" or d.section in ("VAR_INPUT", "VAR_TEMP"):
                    continue
                if isinstance(value, A.Literal) and value.value is True:
                    sets.setdefault(t.name, []).append(s.line)
                else:  # FALSE, an expression, an `=>` binding or VAR_IN_OUT: something can clear it
                    cleared.add(t.name)
            for n, lines in sets.items():
                if n not in cleared:
                    self.add(
                        "SAF004",
                        "ERROR",
                        f"{n}{self._where(pou)} is set TRUE but never reset, so once on it stays on until power-off",
                        lines,
                        f"Add a reset path, e.g. `IF {self.estop_var or 'E_STOP'} OR STOP_PB THEN "
                        f"{n} := FALSE; END_IF;`",
                    )

    def check_seal_in(self):
        for pou in self._logic_pous():
            for s, _, _ in A.walk_stmts(pou.body):
                if not (isinstance(s, A.Assign) and s.target.whole):
                    continue
                n = s.target.name
                if not _seals(s.value, n):
                    continue
                # Self-holding: X := (... OR X) ...  -> needs an AND NOT <something> outside the OR
                if not _has_and_not(s.value, n):
                    self.add(
                        "SAF005",
                        "ERROR",
                        f"{n}{self._where(pou)} holds itself ON (seal-in) but nothing can break the circuit",
                        [s.line],
                        f"Use `{n} := (START_PB OR {n}) AND NOT STOP_PB AND NOT E_STOP;`",
                    )

    def _fb_has_timer(self, fb_name: str, seen: frozenset = frozenset()) -> bool:
        """True if a user FUNCTION_BLOCK (directly or through nested instances) contains a timer."""
        fb = self.prog.function_blocks.get(fb_name)
        if fb is None or fb_name in seen:
            return False
        return any(d.type_name in TIMER_TYPES or self._fb_has_timer(d.type_name, seen | {fb_name}) for d in fb.decls)

    def check_timers(self):
        for pou in self._logic_pous():
            self._check_fb_calls(pou)

    def _check_fb_calls(self, pou: A.POU):
        where = self._where(pou)
        calls: dict[str, list] = {}
        for s, _, parents in A.walk_stmts(pou.body):
            if isinstance(s, A.FBCall):
                calls.setdefault(s.instance, []).append((s, parents))
        used = set()
        for s, _, _ in A.walk_stmts(pou.body):
            for e in A.stmt_exprs(s):
                for x in A.walk_expr(e):
                    if isinstance(x, A.Member):
                        used.add(x.base)
        for d in pou.decls:
            user_fb = d.type_name in self.prog.function_blocks
            if not (d.type_name in STD_FB_TYPES or user_fb):
                continue
            timed = d.type_name in TIMER_TYPES or (user_fb and self._fb_has_timer(d.type_name))
            cs = calls.get(d.name, [])
            if not cs:
                if d.name in used:
                    hint = "IN := ..., PT := T#.." if d.type_name in TIMER_TYPES else "..."
                    self.add(
                        "SAF006",
                        "ERROR",
                        f"{d.type_name} {d.name}{where} is read but never called, so its outputs never change",
                        [d.line],
                        f"Call it once per scan: {d.name}({hint});",
                    )
                else:
                    self.add("SAF006", "INFO", f"{d.type_name} {d.name}{where} is declared but never used", [d.line])
                continue
            if len(cs) > 1:
                self.add(
                    "SAF006",
                    "WARNING",
                    f"{d.name}{where} is called {len(cs)} times per scan; its state gets confused",
                    [c.line for c, _ in cs],
                    "Call each function block instance exactly once per scan.",
                )
            for c, parents in cs:
                if parents and timed:
                    in_loop = any(isinstance(p, (A.For, A.While, A.Repeat)) for p, _ in parents)
                    kind = "timer" if d.type_name in TIMER_TYPES else f"{d.type_name} (contains a timer)"
                    if in_loop:
                        msg = f"{kind} {d.name}{where} is called inside a loop, so it runs several times per scan"
                    else:
                        msg = (
                            f"{kind} {d.name}{where} is only called inside an IF/CASE branch; when the "
                            "branch stops running the timer is frozen and never resets"
                        )
                    hint = f"Call {d.name} unconditionally and put the condition into IN."
                    self.add("SAF006", "WARNING", msg, [c.line], hint)
                if d.type_name in TIMER_TYPES:
                    inp = c.inputs.get("IN")
                    if inp is None and c.positional:
                        inp = c.positional[0]
                    if isinstance(inp, A.Literal) and inp.value is True:
                        self.add(
                            "SAF006",
                            "WARNING",
                            f"timer {d.name}{where} has IN := TRUE, so it times out once and never resets",
                            [c.line],
                            "Drive IN with the condition that should be timed.",
                        )
                    if inp is None:
                        self.add("SAF006", "WARNING", f"timer {d.name}{where} is called without IN", [c.line])
                    pt = c.inputs.get("PT")
                    if pt is None and len(c.positional) > 1:
                        pt = c.positional[1]
                    if isinstance(pt, A.Literal) and pt.value == 0:
                        self.add("SAF006", "WARNING", f"timer {d.name}{where} has a zero preset", [c.line])

    def check_loops(self):
        for s, _, _ in (x for pou in self.prog.pous() for x in A.walk_stmts(pou.body)):
            if isinstance(s, (A.While, A.Repeat)):
                self.add(
                    "SAF011",
                    "WARNING",
                    "WHILE/REPEAT loops can stall the scan cycle and trip the PLC watchdog",
                    [s.line],
                    "Use the scan cycle itself (state machine) or a bounded FOR loop.",
                )

    def check_unused_inputs(self):
        read = set()
        for s, _, _ in A.walk_stmts(self.prog.body):
            for e in A.stmt_exprs(s):
                read |= _names_in(e)
        stop_var = self._var(self.station.stop if self.station else None)
        for n in self.inputs:
            if n in read:
                continue
            if n == self.estop_var:
                self.add(
                    "SAF001",
                    "ERROR",
                    f"emergency stop input {n} is declared but never used",
                    [self.decls[n].line],
                    f"Every actuator must be forced OFF while {n} is active.",
                )
            elif n == stop_var:
                self.add(
                    "SAF005",
                    "ERROR",
                    f"STOP input {n} is declared but never used, so the machine has no stop path",
                    [self.decls[n].line],
                    "STOP must reset the run latch.",
                )
            else:
                self.add("SAF012", "INFO", f"input {n} is declared but never used", [self.decls[n].line])

    # ----------------------------------------------------------- dynamic probes
    def _bool_inputs(self) -> list[str]:
        return [d.name for d in self.prog.decls if d.section == "VAR_INPUT" and d.type_name == "BOOL"]

    def _healthy(self) -> dict:
        """Input values for a healthy machine with nobody touching anything."""
        vals: dict[str, Any] = dict.fromkeys(self._bool_inputs(), False)
        if self.station:
            for sig in self.station.inputs:
                v = self.binding.var(sig.name)
                if v and sig.name in self.binding.inverted:
                    vals[v] = True
        else:
            for n in vals:
                if n.endswith("_OK") or n.endswith("_NC"):
                    vals[n] = True
        return vals

    def _estop_value(self, active: bool) -> bool:
        return (not active) if self.estop_inverted else active

    def _var(self, sig: str | None) -> str | None:
        return self.binding.var(sig) if (sig and self.station) else None

    def _safe_outputs(self) -> list[str]:
        if self.station:
            mapped = [v for v in (self.binding.var(s) for s in self.station.safe_outputs) if v]
            if mapped:
                return mapped
        return list(self.outputs)

    def _random_run(self, interp: Interpreter, rng: random.Random, t: int, scans: int, hold: dict | None = None) -> int:
        names = self._bool_inputs()
        state = self._healthy()
        for _ in range(scans):
            for n in names:
                if rng.random() < 0.08:
                    state[n] = not state[n]
            if self.estop_var:
                state[self.estop_var] = self._estop_value(False) if hold is None else state[self.estop_var]
            if hold:
                state.update(hold)
            for n, v in state.items():
                interp.set(n, v)
            for d in self.prog.decls:
                if d.section == "VAR_INPUT" and d.type_name in ("REAL", "LREAL"):
                    interp.set(d.name, rng.uniform(0, 100))
            interp.scan(t)
            t += SCAN
        return t

    def probe_estop(self):
        if not self.estop_var:
            return
        outs = self._safe_outputs()
        if not outs:
            return
        rng = random.Random(1234)
        failed: dict[str, int] = {}
        restarted: set = set()
        for _trial in range(40):
            interp = Interpreter(self.prog)
            t = 0
            start_var = self._var(self.station.start if self.station else None) or next(
                (n for n in self._bool_inputs() if "START" in n), None
            )
            if start_var:  # get the machine running first
                hold = {**self._healthy(), start_var: True}
                for n, v in hold.items():
                    interp.set(n, v)
                interp.scan(t)
                t += SCAN
                interp.set(start_var, False)
            t = self._random_run(interp, rng, t, rng.randint(5, 300))
            # e-stop hit: outputs must be off in this very scan and stay off
            hold = {self.estop_var: self._estop_value(True)}
            for k in range(30):
                for n in self._bool_inputs():
                    if n != self.estop_var and rng.random() < 0.2:
                        interp.set(n, not interp.get(n))
                interp.set(self.estop_var, self._estop_value(True))
                interp.scan(t)
                t += SCAN
                for o in outs:
                    if interp.get(o):
                        failed.setdefault(o, k)
            # release e-stop with nobody touching anything: nothing may restart
            for n, v in self._healthy().items():
                interp.set(n, v)
            for _ in range(30):
                interp.scan(t)
                t += SCAN
                for o in outs:
                    if interp.get(o):
                        restarted.add(o)
        for o, k in failed.items():
            self.add(
                "SAF002",
                "ERROR",
                f"{o} can stay ON while {self.estop_var} is active" + (" (even in the first scan)" if k == 0 else ""),
                _assign_lines(self.prog, o),
                f"Make every assignment to {o} include `AND NOT {self.estop_var}`, or end the program with "
                f"`IF {self.estop_var} THEN {o} := FALSE; END_IF;`. A real machine also needs a hardwired "
                "safety relay - software alone is not an e-stop.",
            )
        resume_ok = bool(self.station and self.station.auto_resume)
        for o in sorted((restarted - set(failed)) if not resume_ok else ()):
            self.add(
                "SAF015",
                "ERROR",
                f"{o} switches back ON by itself after {self.estop_var} is released",
                _assign_lines(self.prog, o),
                "Clear the run latch on E-STOP so the operator must press START again (EN ISO 13850). Also clear every "
                "pending latch, flag and timer (for example 'box seen' flags and delay timers) while E-STOP is active, "
                "so queued actions cannot fire after it is released.",
            )

    def probe_startup(self):
        outs = self._safe_outputs()
        if self.station and self.station.startup_off is not None:
            outs = [v for v in (self.binding.var(s) for s in self.station.startup_off) if v]
        interp = Interpreter(self.prog)
        bad = set()
        for k in range(100):
            for n, v in self._healthy().items():
                interp.set(n, v)
            interp.scan(k * SCAN)
            bad |= {o for o in outs if interp.get(o)}
        already = {l for f in self.findings if f.rule == "SAF007" for l in f.lines}
        for o in sorted(bad):
            lines = [self.decls[o].line] if self.decls[o].line in already else _assign_lines(self.prog, o)
            if self.decls[o].line in already:
                continue
            self.add(
                "SAF007",
                "ERROR",
                f"{o} switches ON at power-up without any operator command",
                lines,
                "Require a START command (and a healthy E-STOP) before energising actuators.",
            )

    def probe_stop_dominance(self):
        if not self.station or not self.station.start or not self.station.stop:
            return
        start, stop = self._var(self.station.start), self._var(self.station.stop)
        if not start or not stop:
            return
        stop_inv = self.station.stop in self.binding.inverted
        run = [v for v in (self.binding.var(s) for s in self.station.run_outputs) if v]
        interp = Interpreter(self.prog)
        bad = set()
        for k in range(20):
            for n, v in self._healthy().items():
                interp.set(n, v)
            interp.set(start, True)
            interp.set(stop, not stop_inv)
            interp.scan(k * SCAN)
            bad |= {o for o in run if interp.get(o)}
        for o in sorted(bad):
            self.add(
                "SAF008",
                "WARNING",
                f"{o} runs while START and STOP are pressed together (start-dominant)",
                _assign_lines(self.prog, o),
                "STOP must always win: check STOP before START.",
            )

    def probe_interlocks(self):
        if not self.station or not self.station.interlocks:
            return
        pairs: list[tuple[str, str, str, str]] = []
        for a, b in self.station.interlocks:
            va, vb = self.binding.var(a), self.binding.var(b)
            if va and vb:
                pairs.append((va, vb, a, b))
        if not pairs:
            return
        rng = random.Random(99)
        hit = set()
        start_var = self._var(self.station.start)
        names = self._bool_inputs()
        for trial in range(16):
            interp = Interpreter(self.prog)
            t = 0
            state = self._healthy()
            # trial 0-3: operator presses START and leaves the machine alone (normal sequence);
            # later trials: random input changes at different rates
            rate = 0.0 if trial < 4 else (0.002, 0.01, 0.05)[trial % 3]
            for k in range(1500):
                if start_var:
                    state[start_var] = rate == 0.0 and 2 <= k < 6 + trial * 3
                for n in names:
                    if rate and rng.random() < rate:
                        state[n] = not state[n]
                for n, v in state.items():
                    interp.set(n, v)
                interp.scan(t)
                t += SCAN
                for va, vb, _a, _b in pairs:
                    if interp.get(va) and interp.get(vb):
                        hit.add((va, vb))
        for va, vb in sorted(hit):
            self.add(
                "SAF010",
                "ERROR",
                f"{va} and {vb} can be ON at the same time",
                _assign_lines(self.prog, va) + _assign_lines(self.prog, vb),
                f"Interlock them in software: `{va} := ... AND NOT {vb};` (and with auxiliary contacts in hardware).",
            )


def _seals(e, name: str) -> bool:
    """True if `name` is OR-ed into the expression (a seal-in / self-holding contact)."""
    for x in A.walk_expr(e):
        if isinstance(x, A.Binary) and x.op == "OR":
            for side in (x.left, x.right):
                if isinstance(side, A.Name) and side.name == name:
                    return True
    return False


def _has_and_not(e, selfname: str) -> bool:
    """True if a seal-in expression contains an AND-ed negated term that is not the coil itself."""
    if isinstance(e, A.Binary) and e.op == "AND":
        for side in (e.left, e.right):
            if isinstance(side, A.Unary) and side.op == "NOT" and selfname not in _names_in(side):
                return True
            if _has_and_not(side, selfname):
                return True
        return False
    if isinstance(e, A.Binary) and e.op == "OR":
        return False
    return False


def lint(prog: A.Program, station: Station | None = None, binding: Binding | None = None) -> list[Finding]:
    if station is not None and binding is None:
        binding = station.bind(prog)
    return Linter(prog, station, binding).run()
