"""Scan-cycle interpreter for the Structured Text subset.

One call to `scan(now_ms)` = one PLC scan: the program body runs top to
bottom once, using the current input values, and the outputs/locals keep
their values until the next scan (exactly like a real PLC)."""

from __future__ import annotations

from . import ast as A
from .parser import INT_TYPES
from .stdlib import FB_CLASSES, FUNCTIONS, FunctionBlock, convert, is_conversion

MAX_LOOP_ITERATIONS = 10_000


class STRuntimeError(Exception):
    def __init__(self, msg, line=0):
        super().__init__(f"line {line}: {msg}" if line else msg)
        self.msg, self.line = msg, line


class _ExitLoop(Exception):
    pass


class _Return(Exception):
    pass


def default_value(type_name: str):
    if type_name == "BOOL":
        return False
    if type_name in ("REAL", "LREAL"):
        return 0.0
    if type_name == "STRING":
        return ""
    return 0  # INT-likes and TIME (ms)


class Interpreter:
    def __init__(self, program: A.Program):
        self.program = program
        self.vars: dict = {}
        self.types: dict = {}
        self.now_ms = 0
        self.scan_count = 0
        for d in program.decls:
            self.types[d.name] = d.type_name
            if d.type_name in FB_CLASSES:
                self.vars[d.name] = FB_CLASSES[d.type_name]()
            else:
                v = self.eval(d.init) if d.init is not None else default_value(d.type_name)
                self.vars[d.name] = self._coerce(d.type_name, v)

    # ------------------------------------------------------------ public API
    def set(self, name: str, value):
        name = name.upper()
        if name not in self.vars:
            raise KeyError(name)
        self.vars[name] = self._coerce(self.types[name], value)

    def get(self, name: str):
        name = name.upper()
        if "." in name:
            b, m = name.split(".", 1)
            return getattr(self.vars[b], m)
        return self.vars[name]

    def scan(self, now_ms: int | None = None):
        if now_ms is not None:
            self.now_ms = now_ms
        try:
            self.exec_block(self.program.body)
        except _Return:
            pass
        except _ExitLoop:
            pass
        self.scan_count += 1

    def snapshot(self, sections=("VAR_INPUT", "VAR_OUTPUT")) -> dict:
        return {
            d.name: self.vars[d.name]
            for d in self.program.decls
            if d.section in sections and not isinstance(self.vars[d.name], FunctionBlock)
        }

    # ------------------------------------------------------------ execution
    def _coerce(self, type_name, v):
        if type_name == "BOOL":
            return bool(v)
        if type_name in INT_TYPES:
            return int(v)
        if type_name in ("REAL", "LREAL"):
            return float(v)
        if type_name == "TIME":
            return int(v)
        return v

    def exec_block(self, stmts):
        for s in stmts:
            self.exec_stmt(s)

    def exec_stmt(self, s):
        if isinstance(s, A.Assign):
            self.assign(s.target, self.eval(s.value), s.line)
        elif isinstance(s, A.FBCall):
            self.call_fb(s)
        elif isinstance(s, A.If):
            for cond, body in s.branches:
                if self.truth(self.eval(cond), s.line):
                    self.exec_block(body)
                    return
            if s.else_body:
                self.exec_block(s.else_body)
        elif isinstance(s, A.Case):
            sel = self.eval(s.selector)
            for b in s.branches:
                if any(lo <= sel <= hi for lo, hi in b.labels):
                    self.exec_block(b.body)
                    return
            if s.else_body:
                self.exec_block(s.else_body)
        elif isinstance(s, A.For):
            start, end = self.eval(s.start), self.eval(s.end)
            step = self.eval(s.step) if s.step is not None else 1
            if step == 0:
                raise STRuntimeError("FOR loop with step 0", s.line)
            self.assign(A.Target(s.var), start, s.line)
            n = 0
            try:
                while (self.vars[s.var] <= end) if step > 0 else (self.vars[s.var] >= end):
                    self.exec_block(s.body)
                    self.vars[s.var] += step
                    n += 1
                    if n > MAX_LOOP_ITERATIONS:
                        raise STRuntimeError("FOR loop exceeded the watchdog limit", s.line)
            except _ExitLoop:
                pass
        elif isinstance(s, A.While):
            n = 0
            try:
                while self.truth(self.eval(s.cond), s.line):
                    self.exec_block(s.body)
                    n += 1
                    if n > MAX_LOOP_ITERATIONS:
                        raise STRuntimeError("WHILE loop never ended within one scan (PLC watchdog would trip)", s.line)
            except _ExitLoop:
                pass
        elif isinstance(s, A.Repeat):
            n = 0
            try:
                while True:
                    self.exec_block(s.body)
                    n += 1
                    if self.truth(self.eval(s.cond), s.line):
                        break
                    if n > MAX_LOOP_ITERATIONS:
                        raise STRuntimeError(
                            "REPEAT loop never ended within one scan (PLC watchdog would trip)", s.line
                        )
            except _ExitLoop:
                pass
        elif isinstance(s, A.Exit):
            raise _ExitLoop()
        elif isinstance(s, A.Return):
            raise _Return()
        else:  # pragma: no cover
            raise STRuntimeError(f"unsupported statement {type(s).__name__}", s.line)

    def truth(self, v, line):
        if not isinstance(v, bool):
            raise STRuntimeError(f"condition must be BOOL, got {v!r}", line)
        return v

    def assign(self, target: A.Target, value, line):
        if target.name not in self.vars:
            raise STRuntimeError(f"variable {target.name} is not declared", line)
        if target.member:
            fb = self.vars[target.name]
            if not isinstance(fb, FunctionBlock) or target.member not in fb.members():
                raise STRuntimeError(f"{target.key} is not a valid member", line)
            setattr(fb, target.member, value)
        else:
            if isinstance(self.vars[target.name], FunctionBlock):
                raise STRuntimeError(f"cannot assign to function block instance {target.name}", line)
            self.vars[target.name] = self._coerce(self.types[target.name], value)

    def call_fb(self, s: A.FBCall):
        fb = self.vars.get(s.instance)
        if not isinstance(fb, FunctionBlock):
            raise STRuntimeError(f"{s.instance} is not a function block instance", s.line)
        for p, e in s.inputs.items():
            if p not in fb.INPUTS:
                raise STRuntimeError(f"{type(fb).__name__} has no input {p}", s.line)
            setattr(fb, p, self.eval(e))
        fb.execute(self.now_ms)
        fb.calls += 1
        for p, tgt in s.outputs.items():
            if p not in fb.OUTPUTS:
                raise STRuntimeError(f"{type(fb).__name__} has no output {p}", s.line)
            self.assign(tgt, getattr(fb, p), s.line)

    # ------------------------------------------------------------ expressions
    def eval(self, e):
        if isinstance(e, A.Literal):
            return e.value
        if isinstance(e, A.Name):
            if e.name not in self.vars:
                raise STRuntimeError(f"variable {e.name} is not declared", e.line)
            v = self.vars[e.name]
            if isinstance(v, FunctionBlock):
                raise STRuntimeError(f"{e.name} is a function block; use {e.name}.Q", e.line)
            return v
        if isinstance(e, A.Member):
            fb = self.vars.get(e.base)
            if not isinstance(fb, FunctionBlock):
                raise STRuntimeError(f"{e.base} is not a function block instance", e.line)
            if e.member not in fb.members():
                raise STRuntimeError(f"{type(fb).__name__} has no member {e.member}", e.line)
            return getattr(fb, e.member)
        if isinstance(e, A.Unary):
            v = self.eval(e.operand)
            if e.op == "NOT":
                return (not v) if isinstance(v, bool) else ~v
            return -v
        if isinstance(e, A.Binary):
            op = e.op
            if op in ("AND", "OR"):
                l = self.eval(e.left)
                r = self.eval(e.right)
                if isinstance(l, bool) and isinstance(r, bool):
                    return (l and r) if op == "AND" else (l or r)
                return (l & r) if op == "AND" else (l | r)
            l, r = self.eval(e.left), self.eval(e.right)
            if op == "XOR":
                return (l != r) if isinstance(l, bool) else (l ^ r)
            if op == "=":
                return l == r
            if op == "<>":
                return l != r
            if op == "<":
                return l < r
            if op == ">":
                return l > r
            if op == "<=":
                return l <= r
            if op == ">=":
                return l >= r
            if op == "+":
                return l + r
            if op == "-":
                return l - r
            if op == "*":
                return l * r
            if op == "/":
                if r == 0:
                    raise STRuntimeError("division by zero", e.line)
                if isinstance(l, int) and isinstance(r, int):
                    q = abs(l) // abs(r)
                    return q if (l >= 0) == (r >= 0) else -q
                return l / r
            if op == "MOD":
                if r == 0:
                    raise STRuntimeError("MOD by zero", e.line)
                return l - r * int(l / r)
            if op == "**":
                return float(l) ** float(r)
        if isinstance(e, A.Call):
            args = [self.eval(a) for a in e.args]
            if e.named:
                # LIMIT(MN:=, IN:=, MX:=) / SEL(G:=, IN0:=, IN1:=)
                order = {"LIMIT": ["MN", "IN", "MX"], "SEL": ["G", "IN0", "IN1"]}.get(e.func)
                if order:
                    args = [self.eval(e.named[k]) for k in order]
                else:
                    args += [self.eval(v) for v in e.named.values()]
            if is_conversion(e.func):
                return convert(e.func, args[0])
            f = FUNCTIONS.get(e.func)
            if f is None:
                if e.func in self.vars and isinstance(self.vars[e.func], FunctionBlock):
                    raise STRuntimeError(
                        f"function block {e.func} must be called as a statement: {e.func}(...);", e.line
                    )
                raise STRuntimeError(f"unknown function {e.func}", e.line)
            return f(*args)
        raise STRuntimeError(f"cannot evaluate {type(e).__name__}", getattr(e, "line", 0))
