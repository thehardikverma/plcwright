"""Semantic checks for parsed programs (used when matiec is unavailable,
and always by the simulator so runtime errors are caught early)."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from . import ast as A
from .parser import INT_TYPES
from .stdlib import FB_CLASSES, FUNCTIONS, is_conversion


@dataclass
class Issue:
    line: int
    severity: str  # ERROR, WARNING, INFO
    code: str
    message: str

    def to_dict(self):
        return asdict(self)


def _kind(type_name):
    if type_name == "BOOL":
        return "BOOL"
    if type_name in INT_TYPES:
        return "INT"
    if type_name in ("REAL", "LREAL"):
        return "REAL"
    if type_name == "TIME":
        return "TIME"
    if type_name == "STRING":
        return "STRING"
    if type_name in FB_CLASSES:
        return "FB"
    return "ANY"


_FB_MEMBER_KIND = {
    "Q": "BOOL",
    "Q1": "BOOL",
    "QU": "BOOL",
    "QD": "BOOL",
    "ET": "TIME",
    "PT": "TIME",
    "CV": "INT",
    "PV": "INT",
    "IN": "BOOL",
    "CLK": "BOOL",
    "CU": "BOOL",
    "CD": "BOOL",
    "R": "BOOL",
    "LD": "BOOL",
    "S": "BOOL",
    "S1": "BOOL",
    "R1": "BOOL",
}


class Analyzer:
    def __init__(self, prog: A.Program):
        self.prog = prog
        self.issues: list[Issue] = []
        self.decls: dict[str, A.VarDecl] = {}
        for d in prog.decls:
            if d.name in self.decls:
                self.err(d.line, "ST002", f"variable {d.name} is declared twice")
            self.decls[d.name] = d

    def err(self, line, code, msg, sev="ERROR"):
        self.issues.append(Issue(line, sev, code, msg))

    def run(self):
        for d in self.prog.decls:
            if d.init is not None:
                self.expr_kind(d.init)
                if d.type_name in FB_CLASSES:
                    self.err(d.line, "ST003", f"function block {d.name} cannot have an initial value")
        for s, _, _ in A.walk_stmts(self.prog.body):
            self.stmt(s)
        return self.issues

    def stmt(self, s):
        if isinstance(s, A.Assign):
            tk = self.target_kind(s.target, s.line)
            vk = self.expr_kind(s.value)
            self.check_assignable(tk, vk, s.line, s.target.key)
        elif isinstance(s, A.FBCall):
            d = self.decls.get(s.instance)
            if d is None:
                self.err(s.line, "ST001", f"{s.instance} is not declared")
                return
            if d.type_name not in FB_CLASSES:
                self.err(s.line, "ST004", f"{s.instance} is a {d.type_name}, not a function block")
                return
            cls = FB_CLASSES[d.type_name]
            for p, e in s.inputs.items():
                if p not in cls.INPUTS:
                    self.err(s.line, "ST005", f"{d.type_name} has no input {p} (inputs: {', '.join(cls.INPUTS)})")
                vk = self.expr_kind(e)
                self.check_assignable(_FB_MEMBER_KIND.get(p, "ANY"), vk, s.line, f"{s.instance}.{p}")
            for p, t in s.outputs.items():
                if p not in cls.OUTPUTS:
                    self.err(s.line, "ST005", f"{d.type_name} has no output {p}")
                self.target_kind(t, s.line)
        elif isinstance(s, A.If):
            for c, _ in s.branches:
                if self.expr_kind(c) not in ("BOOL", "ANY"):
                    self.err(s.line, "ST006", "IF/ELSIF condition must be BOOL")
        elif isinstance(s, (A.While, A.Repeat)):
            if self.expr_kind(s.cond) not in ("BOOL", "ANY"):
                self.err(s.line, "ST006", "loop condition must be BOOL")
        elif isinstance(s, A.Case):
            if self.expr_kind(s.selector) not in ("INT", "ANY"):
                self.err(s.line, "ST007", "CASE selector must be an integer")
        elif isinstance(s, A.For):
            d = self.decls.get(s.var)
            if d is None:
                self.err(s.line, "ST001", f"loop variable {s.var} is not declared")
            for e in (s.start, s.end, s.step):
                if e is not None:
                    self.expr_kind(e)

    def check_assignable(self, tk, vk, line, what):
        if "ANY" in (tk, vk) or tk == vk:
            return
        if tk == "REAL" and vk == "INT":
            # matiec is strict about this; mirror it
            self.err(
                line,
                "ST008",
                f"type mismatch assigning INT to REAL {what}; use INT_TO_REAL() or a REAL literal like 1.0",
            )
            return
        self.err(line, "ST008", f"type mismatch: cannot assign {vk} to {tk} {what}")

    def target_kind(self, t: A.Target, line):
        d = self.decls.get(t.name)
        if d is None:
            self.err(line, "ST001", f"{t.name} is not declared")
            return "ANY"
        if t.member:
            if d.type_name not in FB_CLASSES:
                self.err(line, "ST005", f"{t.name} has no member {t.member}")
                return "ANY"
            cls = FB_CLASSES[d.type_name]
            if t.member not in cls.INPUTS and t.member not in cls.OUTPUTS:
                self.err(line, "ST005", f"{d.type_name} has no member {t.member}")
            return _FB_MEMBER_KIND.get(t.member, "ANY")
        if d.type_name in FB_CLASSES:
            self.err(line, "ST004", f"cannot assign to function block instance {t.name}")
            return "ANY"
        if d.constant:
            self.err(line, "ST009", f"cannot assign to CONSTANT {t.name}")
        return _kind(d.type_name)

    def expr_kind(self, e):
        if isinstance(e, A.Literal):
            return e.type
        if isinstance(e, A.Name):
            d = self.decls.get(e.name)
            if d is None:
                self.err(e.line, "ST001", f"{e.name} is not declared")
                return "ANY"
            if d.type_name in FB_CLASSES:
                self.err(e.line, "ST004", f"{e.name} is a function block; read an output such as {e.name}.Q")
                return "ANY"
            return _kind(d.type_name)
        if isinstance(e, A.Member):
            d = self.decls.get(e.base)
            if d is None:
                self.err(e.line, "ST001", f"{e.base} is not declared")
                return "ANY"
            cls = FB_CLASSES.get(d.type_name)
            if cls is None or (e.member not in cls.INPUTS and e.member not in cls.OUTPUTS):
                self.err(e.line, "ST005", f"{e.base} has no member {e.member}")
                return "ANY"
            return _FB_MEMBER_KIND.get(e.member, "ANY")
        if isinstance(e, A.Unary):
            k = self.expr_kind(e.operand)
            return k
        if isinstance(e, A.Binary):
            l, r = self.expr_kind(e.left), self.expr_kind(e.right)
            if e.op in ("AND", "OR", "XOR"):
                if "BOOL" in (l, r) and {l, r} - {"BOOL", "ANY"}:
                    self.err(e.line, "ST008", f"{e.op} mixes BOOL with {({l, r} - {'BOOL'}).pop()}")
                return l if l != "ANY" else r
            if e.op in ("=", "<>", "<", ">", "<=", ">="):
                if "ANY" not in (l, r) and l != r:
                    self.err(e.line, "ST008", f"cannot compare {l} with {r}")
                return "BOOL"
            if "BOOL" in (l, r):
                self.err(e.line, "ST008", f"arithmetic '{e.op}' on BOOL")
            if "ANY" in (l, r):
                return "ANY"
            if e.op in ("+", "-") and l != r:
                self.err(e.line, "ST008", f"cannot combine {l} and {r} with '{e.op}'")
            return l
        if isinstance(e, A.Call):
            for a in list(e.args) + list(e.named.values()):
                self.expr_kind(a)
            if is_conversion(e.func):
                return _kind(e.func.partition("_TO_")[2])
            if e.func in self.decls and self.decls[e.func].type_name in FB_CLASSES:
                self.err(
                    e.line, "ST010", f"function block {e.func} must be called as its own statement: {e.func}(...);"
                )
                return "ANY"
            if e.func not in FUNCTIONS:
                self.err(e.line, "ST011", f"unknown function {e.func}")
            return "ANY"
        return "ANY"


def analyze(prog: A.Program) -> list[Issue]:
    return Analyzer(prog).run()
