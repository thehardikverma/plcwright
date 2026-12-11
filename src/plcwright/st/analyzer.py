"""Semantic checks for parsed programs.

The analyzer type-checks every POU in the file the way matiec does (matiec is
strict: INT and DINT do not mix, a REAL needs a REAL literal, bitwise operators
need BYTE/WORD/DWORD...), so the built-in checker catches what the real
compiler would reject even when matiec is not installed. It is also run before
simulation so runtime errors are caught early.

Codes:
  ST001 undeclared name              ST012 array access problem
  ST002 duplicate / clashing name    ST013 bad call (arguments, call statement)
  ST003 FB instance with init value  ST014 FOR loop variable problem
  ST004 function block misuse        ST015 EXIT/CONTINUE outside a loop
  ST005 unknown member/parameter     ST016 type declaration problem
  ST006 condition is not BOOL        ST017 write to a read-only member
  ST007 bad CASE selector            ST018 FUNCTION rule broken
  ST008 type mismatch                ST019 enumeration problem
  ST009 write to a CONSTANT          ST020 matiec compatibility
  ST010 FB called inside expression  ST021 duplicate CASE label
  ST011 unknown function
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from . import ast as A
from .matiec_names import MATIEC_FUNCTION_BLOCKS, MATIEC_FUNCTIONS
from .model import Model, get_model
from .stdlib import FB_CLASSES, FB_PARAM_TYPES, FUNCTIONS, SHIFT_FUNCTIONS, order_args, split_conversion
from .types import (
    FBT,
    ArrayT,
    Elem,
    EnumT,
    StringT,
    StructT,
    SubrangeT,
    Type,
)

__all__ = ["RESERVED_NAMES", "Analyzer", "Issue", "analyze", "reserved_reason"]


def _words(text: str) -> set[str]:
    return set(text.split())


_TYPE_WORDS = _words(
    "BOOL SINT INT DINT LINT USINT UINT UDINT ULINT BYTE WORD DWORD LWORD REAL LREAL "
    "TIME DATE TOD DT TIME_OF_DAY DATE_AND_TIME STRING WSTRING "
    "ANY ANY_NUM ANY_INT ANY_REAL ANY_BIT ANY_DATE ANY_ELEMENTARY ANY_MAGNITUDE ANY_STRING ANY_DERIVED"
)
# Function blocks matiec's standard library adds beyond IEC 61131-3.
_MATIEC_FBS = _words("SEMA RTC INTEGRAL DERIVATIVE PID RAMP HYSTERESIS")
_SFC_WORDS = _words(
    "EN ENO STEP END_STEP INITIAL_STEP TRANSITION END_TRANSITION FROM ACTION END_ACTION "
    "RESOURCE END_RESOURCE ON TASK WITH READ_ONLY READ_WRITE VAR_CONFIG VAR_ACCESS"
)
RESERVED_NAMES = (
    _TYPE_WORDS
    | set(FB_CLASSES)
    | _MATIEC_FBS
    | set(FUNCTIONS)
    | _SFC_WORDS
    | MATIEC_FUNCTIONS
    | MATIEC_FUNCTION_BLOCKS
)


def reserved_reason(name: str) -> str | None:
    """Why matiec rejects `name` as an identifier, or None if it is free to use."""
    if name in _TYPE_WORDS:
        return "the name of a data type"
    if name in FB_CLASSES or name in _MATIEC_FBS or name in MATIEC_FUNCTION_BLOCKS:
        return "the name of a standard function block"
    if name in FUNCTIONS or split_conversion(name) or name in MATIEC_FUNCTIONS:
        return "the name of a standard function"
    if name in _SFC_WORDS:
        return "a reserved IEC 61131-3 keyword"
    return None


@dataclass
class Issue:
    line: int
    severity: str  # ERROR, WARNING, INFO
    code: str
    message: str
    col: int = 0

    def to_dict(self):
        return asdict(self)


# ------------------------------------------------------------ static types
class _Any(Type):
    """Unknown type (after an error): compatible with everything, so errors do not cascade."""

    name = "ANY"

    @property
    def category(self) -> str:
        return "ANY"


class _Lit(Type):
    """An untyped numeric literal (or a generic ANY_INT result such as LEN/TRUNC)."""

    def __init__(self, cat: str, value=None):
        self.cat, self.value = cat, value
        self.name = "INT" if cat == "INT" else "REAL"

    @property
    def category(self) -> str:
        return self.cat


ANY = _Any()
BOOL, TIME = Elem("BOOL"), Elem("TIME")
STRING = StringT(None)
INT_LIT = _Lit("INT")
REAL_LIT = _Lit("REAL")


def _cat(t: Type) -> str:
    return t.category


def _base(t: Type) -> Type:
    return t.base if isinstance(t, SubrangeT) else t


def _tname(t: Type) -> str:
    t = _base(t)
    if isinstance(t, StringT):
        return "STRING"
    return t.name


def _is_lit(t: Type, cat: str | None = None) -> bool:
    return isinstance(t, _Lit) and (cat is None or t.cat == cat)


def _numeric(t: Type) -> bool:
    return _cat(t) in ("INT", "REAL")


def _intlike(t: Type) -> bool:
    return _cat(t) in ("INT", "BIT")


def _unify(a: Type, b: Type) -> Type | None:
    """Common type of two operands (matiec rules), or None if they do not mix."""
    if a is ANY:
        return b
    if b is ANY:
        return a
    a, b = _base(a), _base(b)
    if isinstance(a, _Lit) and isinstance(b, _Lit):
        return a if a.cat == b.cat else None
    if isinstance(b, _Lit):
        a, b = b, a
    if isinstance(a, _Lit):
        if a.cat == "INT" and _cat(b) in ("INT", "BIT"):
            return b
        if a.cat == "INT" and _cat(b) == "BOOL" and a.value in (0, 1):
            return b
        if a.cat == "REAL" and _cat(b) == "REAL":
            return b
        return None
    if isinstance(a, Elem) and isinstance(b, Elem):
        return a if a.name == b.name else None
    if isinstance(a, StringT) and isinstance(b, StringT):
        return a
    return a if a is b else None


def _article(word: str) -> str:
    return "an" if word[:1] in "AEIOU" or word in ("LREAL", "LINT", "LWORD", "UDINT", "UINT", "ULINT", "USINT") else "a"


def _int_range(name: str) -> tuple[int, int]:
    e = Elem(name)
    bits = e.bits
    if name in ("SINT", "INT", "DINT", "LINT"):
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


class Analyzer:
    def __init__(self, prog: A.Program):
        self.prog = prog
        self.model: Model = get_model(prog)
        self.issues: list[Issue] = []
        self.pou: A.POU = prog
        self.scope: dict[str, Type] = {}
        self.decls: dict[str, A.VarDecl] = {}
        self.loop_vars: list[str] = []
        self.loop_depth = 0
        self.assigned: set[str] = set()

    def err(self, line, code, msg, sev="ERROR", col=0):
        self.issues.append(Issue(line, sev, code, msg, col))

    # ------------------------------------------------------------ driver
    def run(self):
        for ri in self.model.issues:
            self.err(ri.line, ri.code, ri.message, ri.severity, ri.col)
        global_names = {**self.prog.types, **self.prog.functions, **self.prog.function_blocks}
        for line, col, msg in getattr(self.prog, "compat_notes", ()):
            self.err(line, "ST020", msg, col=col)
        for td in self.prog.types.values():
            self.check_type_decl(td)
        for pou in self.prog.pous():
            why = reserved_reason(pou.name)
            if why:
                self.err(pou.line, "ST002", f"{pou.kind} name {pou.display or pou.name} is {why}; rename it")
        for td in self.prog.types.values():
            why = reserved_reason(td.name)
            if why:
                self.err(td.line, "ST002", f"type name {td.display or td.name} is {why}; rename it")
        self.check_recursion()
        for pou in self.prog.pous():
            self.check_pou(pou, global_names)
        # stable order: by line, errors before warnings on the same line
        order = {"ERROR": 0, "WARNING": 1, "INFO": 2}
        seen = set()
        unique = []
        for i in sorted(self.issues, key=lambda i: (i.line, order.get(i.severity, 3), i.col)):
            key = (i.line, i.code, i.message)
            if key not in seen:
                seen.add(key)
                unique.append(i)
        self.issues = unique
        self._apply_display_names()
        return self.issues

    def _apply_display_names(self):
        """Show names as the user wrote them (ST is case-insensitive; the AST stores upper case)."""
        import re

        names: dict[str, str] = {}
        for pou in reversed(self.prog.pous()):  # PROGRAM names win over same-named FB locals
            if pou.display and pou.display != pou.name:
                names[pou.name] = pou.display
            for d in pou.decls:
                if d.display and d.display != d.name:
                    names.setdefault(d.name, d.display)
        for td in self.prog.types.values():
            if td.display and td.display != td.name:
                names.setdefault(td.name, td.display)
            if isinstance(td.spec, A.StructSpec):
                for d in td.spec.fields:
                    if d.display and d.display != d.name:
                        names.setdefault(d.name, d.display)
        if not names:
            return
        pat = re.compile(r"(?<![#\w])(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")\b")
        for i in self.issues:
            i.message = pat.sub(lambda m: names[m.group(1)], i.message)

    def check_type_decl(self, td: A.TypeDecl):
        t = self.model.types.get(td.name)
        if isinstance(td.spec, A.EnumSpec):
            for v, disp in zip(td.spec.values, td.spec.displays):
                why = reserved_reason(v)
                if why:
                    self.err(td.line, "ST002", f"enumeration value {disp} is {why}; rename it")
        if isinstance(td.spec, A.StructSpec) and isinstance(t, StructT):
            for d in td.spec.fields:
                why = reserved_reason(d.name)
                if why:
                    self.err(d.line, "ST002", f"field {d.display or d.name} is {why}; rename it", col=d.col)
                if isinstance(d.spec, A.StringType) and d.spec.length:
                    self.err(
                        d.line,
                        "ST020",
                        f"matiec rejects STRING[{d.spec.length}] inside a STRUCT; use STRING",
                        "WARNING",
                        d.col,
                    )
                if d.init is not None and d.name in t.fields:
                    self.check_init(t.fields[d.name], d.init, d.line, f"{td.name}.{d.name}")
        if td.init is not None and t is not None:
            self.check_init(t, td.init, td.line, td.name)
        self.check_matiec_spec(td.spec, td.line)

    def check_matiec_spec(self, spec, line):
        if isinstance(spec, A.ArraySpec) and isinstance(spec.elem, A.ArraySpec):
            self.err(
                line,
                "ST020",
                "matiec does not support ARRAY OF ARRAY; use one multi-dimensional ARRAY[a..b, c..d]",
                "WARNING",
                spec.col,
            )
        if isinstance(spec, A.NamedType) and spec.name == "LTIME":
            self.err(line, "ST020", "matiec does not support LTIME; use TIME", "WARNING", spec.col)
        if isinstance(spec, A.StringType) and spec.wide:
            self.err(line, "ST020", "WSTRING is simulated as STRING; matiec support is limited", "WARNING", spec.col)

    def check_recursion(self):
        calls: dict[str, set[str]] = {}
        for pou in [*self.prog.functions.values(), *self.prog.function_blocks.values()]:
            out = set()
            for s, _, _ in A.walk_stmts(pou.body):
                for e in A.stmt_exprs(s):
                    for x in A.walk_expr(e):
                        if isinstance(x, A.Call) and x.func in self.prog.functions:
                            out.add(x.func)
                if isinstance(s, A.FBCall):
                    out.add(s.instance) if s.instance in self.prog.functions else None
            for d in pou.decls:
                if d.type_name in self.prog.function_blocks:
                    out.add(d.type_name)
            calls[pou.name] = out
        for start in calls:
            stack, seen = [(start, [start])], set()
            while stack:
                node, path = stack.pop()
                for nxt in calls.get(node, ()):
                    if nxt == start:
                        pou = self.prog.functions.get(start) or self.prog.function_blocks[start]
                        what = "calls" if start in self.prog.functions else "contains"
                        self.err(
                            pou.line,
                            "ST018",
                            f"{start} {what} itself ({' -> '.join([*path, start])}); "
                            "recursion is not allowed in IEC 61131-3",
                        )
                        stack = []
                        break
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append((nxt, [*path, nxt]))

    def check_pou(self, pou: A.POU, global_names: dict):
        self.pou = pou
        # types that failed to resolve were already reported (ST016); treat them as unknown to avoid cascades
        self.scope = {k: ANY if getattr(t, "invalid", False) else t for k, t in self.model.vars[pou.name].items()}
        self.decls = {}
        self.loop_vars, self.loop_depth, self.assigned = [], 0, set()
        kind = pou.kind
        for d in pou.decls:
            why = reserved_reason(d.name)
            if why:
                self.err(
                    d.line,
                    "ST002",
                    f"{d.display or d.name} is {why}; matiec does not accept it as a variable name - rename it",
                    col=d.col,
                )
            if d.name in self.decls:
                self.err(d.line, "ST002", f"variable {d.name} is declared twice", col=d.col)
            elif d.name in global_names:
                what = (
                    "type"
                    if d.name in self.prog.types
                    else "FUNCTION"
                    if d.name in self.prog.functions
                    else "FUNCTION_BLOCK"
                )
                self.err(
                    d.line,
                    "ST002",
                    f"variable {d.display or d.name} has the same name as the {what} {d.name} "
                    "(ST names are case-insensitive); rename one of them",
                    col=d.col,
                )
            elif kind == "FUNCTION" and d.name == pou.name:
                self.err(d.line, "ST002", f"variable {d.name} hides the result of FUNCTION {pou.name}", col=d.col)
            self.decls[d.name] = d
        for d in pou.decls:
            self.check_decl(d)
        if kind == "FUNCTION":
            if not pou.body:
                self.err(pou.line, "ST018", f"FUNCTION {pou.name} has no statements (matiec requires a body)")
        for s in pou.body:
            self.stmt(s)
        if kind == "FUNCTION" and pou.body and pou.name not in self.assigned:
            self.err(
                pou.line,
                "ST018",
                f"FUNCTION {pou.name} never assigns its result ({pou.name} := ...;), so it always returns the default",
                "WARNING",
            )

    def check_decl(self, d: A.VarDecl):
        t = self.scope.get(d.name, ANY)
        kind = self.pou.kind
        if kind == "FUNCTION" and d.section == "VAR_INPUT" and isinstance(t, ArrayT):
            self.err(
                d.line,
                "ST018",
                f"FUNCTION {self.pou.name}: array input {d.name} is accepted by matiec but its generated C does "
                "not compile; declare it in VAR_IN_OUT instead, or use a FUNCTION_BLOCK",
                col=d.col,
            )
        if isinstance(t, FBT):
            if d.init is not None:
                self.err(d.line, "ST003", f"function block {d.name} cannot have an initial value", col=d.col)
            if kind == "FUNCTION":
                self.err(
                    d.line,
                    "ST018",
                    f"FUNCTION {self.pou.name} cannot contain function block instances ({d.name} : {t.name}); "
                    "functions have no memory - use a FUNCTION_BLOCK",
                    col=d.col,
                )
            if d.section in ("VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT") and t.pou is None and d.section != "VAR_IN_OUT":
                pass
            return
        if d.init is not None:
            self.check_init(t, d.init, d.line, d.name)
        spec = d.spec
        if isinstance(spec, A.StringType) and spec.length:
            self.err(
                d.line,
                "ST020",
                f"this matiec build mishandles STRING[{spec.length}] declarations; use STRING (max 126 characters)",
                "WARNING",
                d.col,
            )
        if isinstance(spec, A.EnumSpec):
            self.err(
                d.line,
                "ST020",
                f"matiec cannot generate code for an anonymous enumeration; declare it in a TYPE block "
                f"(TYPE {d.display or d.name}_T : ({', '.join(spec.displays)}); END_TYPE)",
                "WARNING",
                d.col,
            )
        if spec is not None:
            self.check_matiec_spec(spec, d.line)

    def check_init(self, t: Type, init, line, what):
        if isinstance(init, A.ArrayInit):
            if not isinstance(t, ArrayT):
                self.err(line, "ST008", f"array initialiser [..] used for {what}, which is a {t.name}")
                return
            n = sum(c if c is not None else 1 for c, _ in init.items)
            if n > t.size:
                self.err(line, "ST016", f"{n} initial values for {what}, which has only {t.size} elements")
            for _, item in init.items:
                if item is not None:
                    self.check_init(t.elem, item, line, f"{what}[]")
            return
        if isinstance(init, A.StructInit):
            if not isinstance(t, StructT):
                self.err(line, "ST008", f"structure initialiser (..) used for {what}, which is a {t.name}")
                return
            for k, v in init.fields.items():
                if k not in t.fields:
                    self.err(line, "ST005", f"{t.name} has no field {k}")
                else:
                    self.check_init(t.fields[k], v, line, f"{what}.{k}")
            return
        vt = self.expr(init)
        self.check_assignable(t, vt, line, what, init)

    # ------------------------------------------------------------ assignability
    def check_assignable(self, tk: Type, vk: Type, line, what, expr=None):
        if tk is ANY or vk is ANY:
            return
        col = getattr(expr, "col", 0)
        if isinstance(tk, FBT):
            self.err(line, "ST004", f"cannot assign to function block instance {what}", col=col)
            return
        if isinstance(tk, ArrayT) or isinstance(vk, ArrayT):
            if isinstance(tk, ArrayT) and isinstance(vk, ArrayT):
                named = not tk.name.startswith("ARRAY[") and tk.name.upper() == vk.name.upper()
                if not named:
                    self.err(
                        line,
                        "ST008",
                        f"whole-array assignment to {what} needs both sides declared with the same named array "
                        "TYPE (TYPE Vec : ARRAY[..] OF ..; END_TYPE); matiec rejects it for inline ARRAY "
                        "declarations - or copy the elements in a FOR loop",
                        col=col,
                    )
            else:
                self.err(line, "ST008", f"type mismatch: cannot assign {vk.name} to {tk.name} {what}", col=col)
            return
        base = _base(tk)
        if isinstance(vk, _Lit):
            if vk.cat == "INT":
                if _cat(base) in ("INT", "BIT"):
                    lo, hi = (tk.lo, tk.hi) if isinstance(tk, SubrangeT) else _int_range(base.name)
                    if vk.value is not None and not (lo <= vk.value <= hi):
                        self.err(
                            line, "ST008", f"{vk.value} does not fit in {tk.name} {what} (range {lo}..{hi})", col=col
                        )
                    return
                if _cat(base) == "BOOL" and vk.value in (0, 1):
                    return
                if _cat(base) == "REAL":
                    self.err(
                        line,
                        "ST008",
                        f"type mismatch assigning INT to REAL {what}; use INT_TO_REAL() or a REAL literal like 1.0",
                        col=col,
                    )
                    return
            elif vk.cat == "REAL" and _cat(base) == "REAL":
                return
            self.err(line, "ST008", f"type mismatch: cannot assign {vk.name} to {_tname(tk)} {what}", col=col)
            return
        if _unify(tk, vk) is not None:
            if isinstance(tk, SubrangeT) and isinstance(expr, A.Literal) and isinstance(expr.value, int):
                if not tk.lo <= expr.value <= tk.hi:
                    self.err(line, "ST008", f"{expr.value} is outside the subrange {tk.lo}..{tk.hi} of {what}", col=col)
            return
        src, dst = _tname(vk), _tname(tk)
        if dst in ("REAL", "LREAL") and _cat(vk) == "INT":
            self.err(line, "ST008", f"type mismatch assigning {src} to {dst} {what}; use {src}_TO_{dst}()", col=col)
            return
        hint = ""
        if isinstance(_base(tk), (Elem, StringT)) and isinstance(_base(vk), (Elem, StringT)):
            if split_conversion(f"{src}_TO_{dst}"):
                hint = f"; convert with {src}_TO_{dst}()"
        self.err(line, "ST008", f"type mismatch: cannot assign {src} to {dst} {what}{hint}", col=col)

    # ------------------------------------------------------------ statements
    def stmt(self, s):
        if isinstance(s, A.Assign):
            tk = self.target_type(s.target, s.line, s.col)
            vk = self.expr(s.value)
            self.check_assignable(tk, vk, s.line, s.target.key, s.value)
        elif isinstance(s, A.FBCall):
            self.fb_call(s)
        elif isinstance(s, A.If):
            for c, body in s.branches:
                if _cat(self.expr(c)) not in ("BOOL", "ANY"):
                    self.err(s.line, "ST006", "IF/ELSIF condition must be BOOL", col=c.col)
                for x in body:
                    self.stmt(x)
            for x in s.else_body or []:
                self.stmt(x)
        elif isinstance(s, (A.While, A.Repeat)):
            if _cat(self.expr(s.cond)) not in ("BOOL", "ANY"):
                self.err(s.line, "ST006", "loop condition must be BOOL", col=s.cond.col)
            self.loop_body(s.body)
        elif isinstance(s, A.Case):
            self.case(s)
        elif isinstance(s, A.For):
            self.for_loop(s)
        elif isinstance(s, (A.Exit, A.Continue)):
            if self.loop_depth == 0:
                kw = "EXIT" if isinstance(s, A.Exit) else "CONTINUE"
                self.err(s.line, "ST015", f"{kw} is only allowed inside FOR/WHILE/REPEAT", col=s.col)

    def loop_body(self, body):
        self.loop_depth += 1
        for x in body:
            self.stmt(x)
        self.loop_depth -= 1

    def for_loop(self, s: A.For):
        vt = self.scope.get(s.var)
        if vt is None:
            self.err(s.line, "ST001", f"loop variable {s.var} is not declared", col=s.col)
            vt = ANY
        elif _cat(vt) not in ("INT", "BIT", "ANY"):
            self.err(s.line, "ST014", f"FOR loop variable {s.var} must be an integer type, not {vt.name}", col=s.col)
            vt = ANY
        elif self.decls.get(s.var) and self.decls[s.var].constant:
            self.err(s.line, "ST009", f"cannot use CONSTANT {s.var} as a loop variable", col=s.col)
        for part, e in (("start", s.start), ("end", s.end), ("step", s.step)):
            if e is not None:
                self.check_assignable(vt, self.expr(e), s.line, f"FOR {part} of {s.var}", e)
        if s.step is not None and isinstance(s.step, A.Literal) and s.step.value == 0:
            self.err(s.line, "ST014", "FOR loop step 0 never ends", col=s.step.col)
        self.loop_vars.append(s.var)
        self.loop_body(s.body)
        self.loop_vars.pop()

    def case(self, s: A.Case):
        sk = self.expr(s.selector)
        cat = _cat(sk)
        if cat not in ("INT", "BIT", "ENUM", "ANY"):
            self.err(s.line, "ST007", "CASE selector must be an integer or an enumeration", col=s.selector.col)
        seen: dict = {}
        for b in s.branches:
            for lo, hi in b.labels:
                for v in {lo, hi}:
                    if isinstance(v, int):
                        if cat == "ENUM":
                            self.err(
                                b.line,
                                "ST019",
                                f"CASE label {v} is an integer but the selector is {sk.name}, so the branch never "
                                f"runs; use a {sk.name} value",
                                sev="WARNING",
                            )
                    else:
                        self.case_enum_label(v, sk, b.line)
                if lo != hi and not (isinstance(lo, int) and isinstance(hi, int)):
                    self.err(b.line, "ST019", "ranges (a..b) are only allowed for integer CASE labels")
                    continue
                if isinstance(lo, int) and isinstance(hi, int):
                    for prev_lo, prev_hi, pline in seen.get("int", []):
                        if lo <= prev_hi and prev_lo <= hi:
                            label = str(lo) if lo == hi else f"{lo}..{hi}"
                            self.err(
                                b.line,
                                "ST021",
                                f"CASE label {label} overlaps a label on line {pline}; only the first branch can run",
                                "WARNING",
                            )
                            break
                    seen.setdefault("int", []).append((lo, hi, b.line))
                else:
                    key = str(lo).split("#")[-1]
                    if key in seen.setdefault("enum", {}):
                        self.err(
                            b.line,
                            "ST021",
                            f"CASE label {key} is already used on line {seen['enum'][key]}",
                            "WARNING",
                        )
                    seen["enum"][key] = b.line
            for x in b.body:
                self.stmt(x)
        for x in s.else_body or []:
            self.stmt(x)

    def case_enum_label(self, v: str, sk: Type, line):
        if "#" in v:
            tname, val = v.split("#", 1)
            t = self.model.types.get(tname)
            if not isinstance(t, EnumT) or val not in t.members:
                self.err(line, "ST019", f"{v} is not a known enumeration value")
                return
            if isinstance(sk, EnumT) and sk is not t:
                self.err(line, "ST019", f"CASE label {v} does not belong to {sk.name}")
            return
        if isinstance(sk, EnumT):
            if v not in sk.members:
                self.err(line, "ST019", f"{v} is not a value of {sk.name} ({', '.join(sk.values)})")
            return
        if self.decls.get(v) is not None and self.decls[v].constant:
            self.err(line, "ST019", f"CASE label {v}: matiec only accepts literals here, not CONSTANT variables")
            return
        if sk is not ANY:
            self.err(line, "ST019", f"CASE label {v} is not an integer literal or a value of the selector's type")

    def fb_call(self, s: A.FBCall):
        d = self.decls.get(s.instance)
        t = self.scope.get(s.instance)
        if d is None or t is None:
            if s.instance in self.prog.functions:
                self.err(
                    s.line,
                    "ST013",
                    f"{s.instance} is a FUNCTION: use its result in an expression (x := {s.instance}(...);); "
                    "matiec rejects call statements",
                    col=s.col,
                )
                f = self.prog.functions[s.instance]
                self.user_call_args(f, s.positional, s.inputs, s.outputs, s.line, col=s.col)
                return
            self.err(s.line, "ST001", f"{s.instance} is not declared", col=s.col)
            return
        if not isinstance(t, FBT):
            self.err(s.line, "ST004", f"{s.instance} is a {t.name}, not a function block", col=s.col)
            return
        if t.std is not None:
            cls = FB_CLASSES[t.name]
            ptypes = FB_PARAM_TYPES[t.name]
            if len(s.positional) > len(cls.INPUTS):
                self.err(s.line, "ST013", f"{t.name} takes at most {len(cls.INPUTS)} inputs", col=s.col)
            for p, e in zip(cls.INPUTS, s.positional):
                self.check_assignable(Elem(ptypes[p]), self.expr(e), s.line, f"{s.instance}.{p}", e)
            for p, e in s.inputs.items():
                vk = self.expr(e)
                if p not in cls.INPUTS:
                    hint = " (it is an output; bind it with =>)" if p in cls.OUTPUTS else ""
                    self.err(
                        s.line,
                        "ST005",
                        f"{t.name} has no input {p}{hint} (inputs: {', '.join(cls.INPUTS)})",
                        col=e.col,
                    )
                    continue
                self.check_assignable(Elem(ptypes[p]), vk, s.line, f"{s.instance}.{p}", e)
            for p, tgt in s.outputs.items():
                tk = self.target_type(tgt, s.line, s.col)
                if p not in cls.OUTPUTS:
                    self.err(s.line, "ST005", f"{t.name} has no output {p} (outputs: {', '.join(cls.OUTPUTS)})")
                    continue
                self.check_output_binding(Elem(ptypes[p]), tk, s.line, f"{s.instance}.{p}", tgt)
            return
        assert t.pou is not None
        self.user_call_args(t.pou, s.positional, s.inputs, s.outputs, s.line, s.instance, s.col)

    def check_output_binding(self, src: Type, tk: Type, line, what, tgt: A.Target):
        if tk is ANY:
            return
        if _unify(tk, src) is None or (isinstance(tk, Elem) and isinstance(src, Elem) and tk.name != src.name):
            self.err(line, "ST008", f"type mismatch: output {what} is {_tname(src)} but {tgt.key} is {_tname(tk)}")

    def user_call_args(self, pou: A.POU, positional, named, outputs, line, instance=None, col=0):
        owner = instance or pou.name
        types = self.model.vars[pou.name]
        params = [d for d in pou.decls if d.section in ("VAR_INPUT", "VAR_IN_OUT")]
        outs = {d.name for d in pou.decls if d.section == "VAR_OUTPUT"}
        if len(positional) > len(params):
            self.err(line, "ST013", f"{pou.name} takes at most {len(params)} input(s), got {len(positional)}", col=col)
        given = [(d.name, e) for d, e in zip(params, positional)] + list(named.items())
        pnames = {d.name: d for d in params}
        for p, e in given:
            vk = self.expr(e)
            d = pnames.get(p)
            if d is None:
                hint = " (it is an output; bind it with =>)" if p in outs else ""
                names = ", ".join(pnames) or "none"
                self.err(line, "ST005", f"{pou.name} has no input {p}{hint} (inputs: {names})", col=e.col)
                continue
            if d.section == "VAR_IN_OUT" and A.root_name(e) is None:
                self.err(line, "ST013", f"VAR_IN_OUT {p} of {pou.name} must be given a variable, not an expression")
            self.check_assignable(types[p], vk, line, f"{owner}.{p}", e)
        bound = {p for p, _ in given}
        for d in params:
            if d.section == "VAR_IN_OUT" and d.name not in bound and instance is None:
                self.err(line, "ST013", f"VAR_IN_OUT {d.name} of {pou.name} must be passed in every call")
        for p, tgt in outputs.items():
            tk = self.target_type(tgt, line, 0)
            if p not in outs:
                self.err(line, "ST005", f"{pou.name} has no output {p} (outputs: {', '.join(outs) or 'none'})")
                continue
            self.check_output_binding(types[p], tk, line, f"{owner}.{p}", tgt)

    # ------------------------------------------------------------ l-values
    def target_type(self, t: A.Target, line, col=0) -> Type:
        d = self.decls.get(t.name)
        vt = self.scope.get(t.name)
        if vt is None:
            self.err(line, "ST001", f"{t.name} is not declared", col=col)
            return ANY
        if self.pou.kind == "FUNCTION" and t.name == self.pou.name and t.whole:
            self.assigned.add(t.name)
            return vt
        if t.whole and t.name in self.loop_vars:
            self.err(line, "ST014", f"FOR loop variable {t.name} must not be assigned inside the loop", col=col)
        if d is not None and d.constant:
            self.err(line, "ST009", f"cannot assign to CONSTANT {t.name}", col=col)
            return self.expr(t.as_expr(line))
        if t.whole:
            if isinstance(vt, FBT):
                self.err(line, "ST004", f"cannot assign to function block instance {t.name}", col=col)
                return ANY
            return vt
        if t.member is not None:
            if isinstance(vt, FBT):
                return self.fb_member(vt, t.name, t.member, line, write=True, col=col)
            if isinstance(vt, StructT):
                return self.struct_field(vt, t.name, t.member, line, col)
            self.err(line, "ST005", f"{t.name} has no member {t.member}", col=col)
            return ANY
        access = t.access
        if isinstance(access, A.FieldAccess):
            ot = self.expr(access.obj)
            if isinstance(ot, FBT):
                return self.fb_member(ot, A.format_expr(access.obj), access.member, line, write=True, col=col)
        return self.expr(access)

    # ------------------------------------------------------------ expressions
    def expr(self, e) -> Type:
        if isinstance(e, A.Literal):
            if e.typed:
                if e.typed == "BOOL":
                    return BOOL
                lt = Elem(e.typed)
                if e.type == "INT" and _cat(lt) in ("INT", "BIT"):
                    lo, hi = _int_range(e.typed)
                    if not lo <= e.value <= hi:
                        self.err(e.line, "ST008", f"{e.value} does not fit in {e.typed} (range {lo}..{hi})", col=e.col)
                if e.type == "REAL" and _cat(lt) != "REAL":
                    self.err(e.line, "ST008", f"{e.typed}# needs an integer literal", col=e.col)
                if e.type == "INT" and _cat(lt) == "REAL":
                    self.err(e.line, "ST008", f"{e.typed}#{e.value}: REAL literals need a decimal point", col=e.col)
                return lt
            if e.type == "INT":
                return _Lit("INT", e.value)
            if e.type == "REAL":
                return _Lit("REAL", e.value)
            if e.type == "BOOL":
                return BOOL
            if e.type in ("STRING", "WSTRING"):
                return STRING
            return Elem(e.type)
        if isinstance(e, A.EnumLiteral):
            t = self.model.types.get(e.type_name)
            if not isinstance(t, EnumT):
                self.err(e.line, "ST019", f"{e.type_name} is not an enumeration type", col=e.col)
                return ANY
            if e.value not in t.members:
                self.err(e.line, "ST019", f"{e.value} is not a value of {t.name} ({', '.join(t.values)})", col=e.col)
            return t
        if isinstance(e, A.Name):
            return self.name(e)
        if isinstance(e, A.Member):
            vt = self.scope.get(e.base)
            if vt is None:
                self.err(e.line, "ST001", f"{e.base} is not declared", col=e.col)
                return ANY
            return self.member_of(vt, e.base, e.member, e.line, e.col)
        if isinstance(e, A.FieldAccess):
            ot = self.expr(e.obj)
            return self.member_of(ot, A.format_expr(e.obj), e.member, e.line, e.col)
        if isinstance(e, A.Index):
            return self.index(e)
        if isinstance(e, A.Unary):
            return self.unary(e)
        if isinstance(e, A.Binary):
            return self.binary(e)
        if isinstance(e, A.Call):
            return self.call(e)
        if isinstance(e, (A.ArrayInit, A.StructInit)):
            self.err(e.line, "ST008", "initialisers [..] / (..) are only allowed in declarations", col=e.col)
            return ANY
        return ANY

    def name(self, e: A.Name) -> Type:
        vt = self.scope.get(e.name)
        if vt is not None:
            if isinstance(vt, FBT):
                self.err(e.line, "ST004", f"{e.name} is a function block; read an output such as {e.name}.Q", col=e.col)
                return ANY
            return vt
        cands = self.model.enum_values.get(e.name)
        if cands:
            if len(cands) > 1:
                types = ", ".join(c.enum.name for c in cands)
                self.err(
                    e.line,
                    "ST019",
                    f"{e.name} is ambiguous (a value of {types}); write it as {cands[0].enum.name}#{e.name}",
                    col=e.col,
                )
            return cands[0].enum
        if e.name in self.prog.functions:
            self.err(e.line, "ST013", f"FUNCTION {e.name} must be called with parentheses: {e.name}(...)", col=e.col)
            return ANY
        self.err(e.line, "ST001", f"{e.name} is not declared", col=e.col)
        return ANY

    def member_of(self, vt: Type, path: str, member: str, line, col=0) -> Type:
        if vt is ANY:
            return ANY
        if isinstance(vt, FBT):
            return self.fb_member(vt, path, member, line, col=col)
        if isinstance(vt, StructT):
            return self.struct_field(vt, path, member, line, col)
        self.err(line, "ST005", f"{path} has no member {member} ({path} is a {vt.name})", col=col)
        return ANY

    def struct_field(self, t: StructT, path, member, line, col=0) -> Type:
        ft = t.fields.get(member)
        if ft is None:
            fields = ", ".join(t.displays.get(f, f) for f in t.fields)
            self.err(line, "ST005", f"{path} has no field {member} ({t.name} fields: {fields})", col=col)
            return ANY
        return ft

    def fb_member(self, t: FBT, path, member, line, write=False, col=0) -> Type:
        if t.std is not None:
            cls = FB_CLASSES[t.name]
            if member not in cls.INPUTS and member not in cls.OUTPUTS:
                self.err(
                    line,
                    "ST005",
                    f"{path} has no member {member} ({t.name} has {', '.join([*cls.INPUTS, *cls.OUTPUTS])})",
                    col=col,
                )
                return ANY
            if write and member in cls.OUTPUTS:
                self.err(
                    line,
                    "ST017",
                    f"{path}.{member} is an output of {t.name}; outputs are read-only from outside",
                    col=col,
                )
            return Elem(FB_PARAM_TYPES[t.name][member])
        assert t.pou is not None
        d = t.pou.decl(member)
        if d is None:
            self.err(line, "ST005", f"{path} has no member {member} ({t.name})", col=col)
            return ANY
        if write and d.section != "VAR_INPUT":
            self.err(
                line,
                "ST017",
                f"{path}.{member} is not an input of {t.name}; only VAR_INPUT can be written from outside",
                col=col,
            )
        return self.model.vars[t.name][member]

    def index(self, e: A.Index) -> Type:
        ot = self.expr(e.obj)
        for i in e.indices:
            it = self.expr(i)
            if not (_intlike(it) or it is ANY):
                self.err(e.line, "ST012", f"array index must be an integer, not {it.name}", col=i.col)
        if ot is ANY:
            return ANY
        if not isinstance(ot, ArrayT):
            self.err(e.line, "ST012", f"{A.format_expr(e.obj)} is not an array ({ot.name})", col=e.col)
            return ANY
        if len(e.indices) != len(ot.dims):
            self.err(
                e.line,
                "ST012",
                f"{A.format_expr(e.obj)} has {len(ot.dims)} dimension(s) but {len(e.indices)} index(es) were given",
                col=e.col,
            )
            return ot.elem
        for i, (lo, hi) in zip(e.indices, ot.dims):
            v = self.model.const_value(i)
            if isinstance(v, int) and not isinstance(v, bool) and not lo <= v <= hi:
                self.err(
                    e.line, "ST012", f"index {v} is outside the bounds {lo}..{hi} of {A.format_expr(e.obj)}", col=i.col
                )
        return ot.elem

    def unary(self, e: A.Unary) -> Type:
        k = self.expr(e.operand)
        if k is ANY:
            return ANY
        cat = _cat(k)
        if e.op == "NOT":
            if cat in ("BOOL", "BIT") or _is_lit(k, "INT"):
                return k
            if cat == "INT":
                self.err(
                    e.line,
                    "ST008",
                    f"NOT on {k.name} is rejected by matiec; NOT works on BOOL and bit strings (BYTE/WORD/DWORD)",
                    col=e.col,
                )
                return k
            self.err(e.line, "ST008", f"NOT cannot be applied to {k.name}", col=e.col)
            return ANY
        if cat in ("REAL", "TIME") or _is_lit(k):
            return k
        if cat == "INT":
            if _tname(k).startswith("U"):
                self.err(e.line, "ST008", f"cannot negate unsigned {k.name}", col=e.col)
            return k
        self.err(e.line, "ST008", f"unary '-' cannot be applied to {k.name}", col=e.col)
        return ANY

    def binary(self, e: A.Binary) -> Type:
        l, r = self.expr(e.left), self.expr(e.right)
        op = e.op
        if l is ANY or r is ANY:
            if op in ("=", "<>", "<", ">", "<=", ">="):
                return BOOL
            return l if r is ANY else r
        lc, rc = _cat(l), _cat(r)
        if op in ("AND", "OR", "XOR"):
            if "BOOL" in (lc, rc) and {lc, rc} - {"BOOL"}:
                other = next(x for x in (l, r) if _cat(x) != "BOOL")
                if not (_is_lit(other, "INT") and other.value in (0, 1)):  # type: ignore[attr-defined]
                    self.err(e.line, "ST008", f"{op} mixes BOOL with {_tname(other)}", col=e.col)
                    return BOOL
                return BOOL
            u = _unify(l, r)
            if u is None:
                self.err(e.line, "ST008", f"{op} mixes {_tname(l)} with {_tname(r)}", col=e.col)
                return ANY
            if _cat(u) == "INT" and not _is_lit(u):
                self.err(
                    e.line,
                    "ST008",
                    f"bitwise {op} on {_tname(u)} is rejected by matiec; use BYTE/WORD/DWORD "
                    f"(e.g. {_tname(u)}_TO_WORD()) or compare to get a BOOL",
                    col=e.col,
                )
            elif _cat(u) not in ("BOOL", "BIT", "INT"):
                self.err(e.line, "ST008", f"{op} cannot be applied to {_tname(u)}", col=e.col)
            return u
        if op in ("=", "<>", "<", ">", "<=", ">="):
            u = _unify(l, r)
            if u is None:
                self.err(e.line, "ST008", f"cannot compare {_tname(l)} with {_tname(r)}", col=e.col)
            elif _cat(u) == "ENUM" and op not in ("=", "<>"):
                self.err(e.line, "ST008", f"enumeration values can only be compared with = and <>, not {op}", col=e.col)
            elif _cat(u) in ("ARRAY", "STRUCT", "FB"):
                self.err(e.line, "ST008", f"cannot compare {_tname(u)} values with {op}", col=e.col)
            return BOOL
        # arithmetic
        if "BOOL" in (lc, rc):
            self.err(e.line, "ST008", f"arithmetic '{op}' on BOOL", col=e.col)
            return ANY
        timeish = {"TIME", "DT", "TOD", "DATE"}
        if lc in timeish or rc in timeish:
            return self.time_arith(e, l, r)
        if "STRING" in (lc, rc):
            hint = "; use CONCAT()" if op == "+" else ""
            self.err(e.line, "ST008", f"arithmetic '{op}' on STRING{hint}", col=e.col)
            return ANY
        if op == "**":
            if lc == "INT" and not _is_lit(l):
                self.err(
                    e.line, "ST008", f"'**' needs a REAL base, not {_tname(l)}; use {_tname(l)}_TO_REAL()", col=e.col
                )
                return ANY
            if not _numeric(r):
                self.err(e.line, "ST008", f"'**' exponent must be a number, not {_tname(r)}", col=e.col)
            return REAL_LIT if _is_lit(l) else l
        if lc not in ("INT", "REAL", "BIT") or rc not in ("INT", "REAL", "BIT"):
            self.err(e.line, "ST008", f"cannot combine {_tname(l)} and {_tname(r)} with '{op}'", col=e.col)
            return ANY
        u = _unify(l, r)
        if u is None:
            hint = ""
            if (lc == "REAL" and _is_lit(r, "INT")) or (rc == "REAL" and _is_lit(l, "INT")):
                hint = "; write the number as a REAL literal (2.0, not 2)"
            elif lc != rc or _tname(l) != _tname(r):
                hint = f"; convert one side, e.g. {_tname(r)}_TO_{_tname(l)}()" if not _is_lit(r) else ""
            self.err(e.line, "ST008", f"cannot combine {_tname(l)} and {_tname(r)} with '{op}'{hint}", col=e.col)
            return ANY
        if _cat(u) == "BIT" and not _is_lit(u):
            self.err(
                e.line,
                "ST008",
                f"arithmetic '{op}' on {_tname(u)} is rejected by matiec; convert with {_tname(u)}_TO_INT() first",
                col=e.col,
            )
        if op == "MOD" and _cat(u) == "REAL":
            self.err(e.line, "ST008", "MOD needs integers, not REAL", col=e.col)
        if op == "/" and isinstance(e.right, A.Literal) and e.right.value == 0:
            self.err(e.line, "ST008", "division by zero", col=e.right.col)
        if op == "MOD" and isinstance(e.right, A.Literal) and e.right.value == 0:
            self.err(e.line, "ST008", "MOD by zero", col=e.right.col)
        return u

    def time_arith(self, e: A.Binary, l: Type, r: Type) -> Type:
        lc, rc, op = _cat(l), _cat(r), e.op
        table = {
            ("TIME", "+", "TIME"): "TIME",
            ("TIME", "-", "TIME"): "TIME",
            ("DT", "+", "TIME"): "DT",
            ("DT", "-", "TIME"): "DT",
            ("DT", "-", "DT"): "TIME",
            ("TOD", "+", "TIME"): "TOD",
            ("TOD", "-", "TIME"): "TOD",
            ("TOD", "-", "TOD"): "TIME",
            ("DATE", "-", "DATE"): "TIME",
        }
        res = table.get((lc, op, rc))
        if res:
            return Elem(res)
        if lc == "TIME" and op in ("*", "/") and rc in ("INT", "REAL"):
            return Elem("TIME")
        if lc in ("INT", "REAL") and op == "*" and rc == "TIME":
            return Elem("TIME")
        self.err(e.line, "ST008", f"cannot combine {_tname(l)} and {_tname(r)} with '{op}'", col=e.col)
        return ANY

    # ------------------------------------------------------------ calls
    def call(self, e: A.Call) -> Type:
        func = e.func
        pou = self.prog.functions.get(func)
        if pou is not None:
            self.user_call_args(pou, e.args, e.named, e.outputs, e.line, col=e.col)
            return self.model.returns.get(func, ANY)
        vt = self.scope.get(func)
        if isinstance(vt, FBT):
            for a in [*e.args, *e.named.values()]:
                self.expr(a)
            self.err(
                e.line, "ST010", f"function block {func} must be called as its own statement: {func}(...);", col=e.col
            )
            return ANY
        if func in self.prog.function_blocks:
            self.err(e.line, "ST010", f"{func} is a FUNCTION_BLOCK type: declare an instance and call that", col=e.col)
            return ANY
        if e.outputs:
            self.err(e.line, "ST013", f"standard function {func} has no outputs to bind with =>", col=e.col)
        argt = [self.expr(a) for a in e.args]
        namedt = {k: self.expr(v) for k, v in e.named.items()}
        conv = split_conversion(func)
        if conv is not None:
            return self.conversion(e, conv, argt + list(namedt.values()))
        if func not in FUNCTIONS:
            self.err(e.line, "ST011", f"unknown function {func}", col=e.col)
            return ANY
        try:
            types = order_args(func, argt, namedt) if namedt else argt
        except KeyError as k:
            self.err(e.line, "ST005", f"{func} has no parameter {k.args[0]}", col=e.col)
            return ANY
        if any(t is None for t in types):
            self.err(e.line, "ST013", f"missing argument in call to {func}", col=e.col)
            return ANY
        return self.std_call(e, func, list(types))

    def conversion(self, e: A.Call, conv, args) -> Type:
        src, dst = conv
        if len(args) != 1:
            self.err(e.line, "ST013", f"{e.func} takes exactly one argument", col=e.col)
            return ANY
        a = args[0]
        ok = a is ANY or _tname(a) == src or (_is_lit(a, "INT") and src not in ("REAL", "LREAL", "STRING"))
        ok = ok or (_is_lit(a, "REAL") and src in ("REAL", "LREAL")) or (src == "STRING" and _cat(a) == "STRING")
        ok = ok or (src == "BOOL" and _cat(a) == "BOOL")
        if not ok:
            self.err(
                e.line,
                "ST008",
                f"{e.func} expects {_article(src)} {src} argument, got {_tname(a)}"
                + (f"; use {_tname(a)}_TO_{dst}()" if split_conversion(f"{_tname(a)}_TO_{dst}") else ""),
                col=e.col,
            )
        return STRING if dst == "STRING" else Elem(dst)

    def std_call(self, e: A.Call, func: str, a: list) -> Type:
        def bad(msg):
            self.err(e.line, "ST008" if "type" in msg or "expects" in msg else "ST013", f"{func}: {msg}", col=e.col)
            return ANY

        n = len(a)

        def arity(lo, hi=None):
            hi = lo if hi is None else hi
            if not lo <= n <= hi:
                want = str(lo) if lo == hi else f"{lo}..{hi}" if hi < 99 else f"at least {lo}"
                bad(f"takes {want} argument(s), got {n}")
                return False
            return True

        def same(ts, allowed=None, what="arguments"):
            u: Type | None = ts[0]
            for t in ts[1:]:
                u = _unify(u, t) if u is not None else None
            if u is None:
                return bad(f"{what} must all have the same type (got {', '.join(_tname(t) for t in ts)})")
            if allowed and _cat(u) not in allowed and u is not ANY:
                return bad(f"expects {'/'.join(allowed)} {what}, got {_tname(u)}")
            return u

        if func in ("ABS",):
            return same(a, ("INT", "REAL")) if arity(1) else ANY
        if func in ("SQRT", "LN", "LOG", "EXP", "SIN", "COS", "TAN", "ASIN", "ACOS", "ATAN"):
            if not arity(1):
                return ANY
            if _is_lit(a[0], "INT") or _cat(a[0]) == "INT":
                return bad(f"expects a REAL argument, got {_tname(a[0])}; use a REAL literal or INT_TO_REAL()")
            return same(a, ("REAL",))
        if func == "EXPT":
            if not arity(2):
                return ANY
            if _cat(a[0]) not in ("REAL", "ANY"):
                return bad(f"expects a REAL base, got {_tname(a[0])}")
            if not (_numeric(a[1]) or a[1] is ANY):
                return bad(f"expects a numeric exponent, got {_tname(a[1])}")
            return a[0]
        if func == "TRUNC":
            if not arity(1):
                return ANY
            if _cat(a[0]) not in ("REAL", "ANY"):
                return bad(f"expects a REAL argument, got {_tname(a[0])}")
            return INT_LIT
        if func in ("ADD", "MUL"):
            return same(a, ("INT", "REAL", "TIME")) if arity(2, 99) else ANY
        if func in ("SUB", "DIV"):
            return same(a, ("INT", "REAL", "TIME")) if arity(2) else ANY
        if func == "MOD":
            return same(a, ("INT",)) if arity(2) else ANY
        if func == "MOVE":
            return a[0] if arity(1) else ANY
        if func in ("GT", "GE", "EQ", "LE", "LT", "NE"):
            if arity(2, 2 if func == "NE" else 99):
                same(a)
            return BOOL
        if func == "SEL":
            if not arity(3):
                return ANY
            if _cat(a[0]) not in ("BOOL", "ANY"):
                bad(f"selector G must be BOOL, got {_tname(a[0])}")
            return same(a[1:], what="IN0 and IN1")
        if func in ("MAX", "MIN"):
            return same(a) if arity(2, 99) else ANY
        if func == "LIMIT":
            return same(a, what="MN, IN and MX") if arity(3) else ANY
        if func == "MUX":
            if not arity(3, 99):
                return ANY
            if not (_intlike(a[0]) or a[0] is ANY):
                bad(f"selector K must be an integer, got {_tname(a[0])}")
            return same(a[1:], what="inputs")
        if func in SHIFT_FUNCTIONS:
            if not arity(2):
                return ANY
            if _cat(a[0]) not in ("BIT", "ANY") and not _is_lit(a[0], "INT"):
                return bad(
                    f"expects a bit string (BYTE/WORD/DWORD/LWORD) to shift, got {_tname(a[0])}; "
                    f"use {_tname(a[0])}_TO_WORD() first"
                )
            if not (_intlike(a[1]) or a[1] is ANY):
                bad(f"shift count N must be an integer, got {_tname(a[1])}")
            return a[0]
        string_sigs = {
            "LEN": ("S",),
            "LEFT": ("S", "I"),
            "RIGHT": ("S", "I"),
            "MID": ("S", "I", "I"),
            "INSERT": ("S", "S", "I"),
            "DELETE": ("S", "I", "I"),
            "REPLACE": ("S", "S", "I", "I"),
            "FIND": ("S", "S"),
        }
        if func in string_sigs or func == "CONCAT":
            sig = string_sigs.get(func) or ("S",) * max(n, 2)
            if not arity(len(sig), 99 if func == "CONCAT" else None):
                return ANY
            for k, (want, t) in enumerate(zip(sig, a), 1):
                if t is ANY:
                    continue
                if want == "S" and _cat(t) != "STRING":
                    bad(f"argument {k} must be a STRING, got {_tname(t)}")
                if want == "I" and not _intlike(t):
                    bad(f"argument {k} must be an integer, got {_tname(t)}")
            return INT_LIT if func in ("LEN", "FIND") else STRING
        time_sigs = {
            "ADD_TIME": ("TIME", "TIME", "TIME"),
            "SUB_TIME": ("TIME", "TIME", "TIME"),
            "MULTIME": ("TIME", "NUM", "TIME"),
            "DIVTIME": ("TIME", "NUM", "TIME"),
            "ADD_TOD_TIME": ("TOD", "TIME", "TOD"),
            "ADD_DT_TIME": ("DT", "TIME", "DT"),
            "SUB_DATE_DATE": ("DATE", "DATE", "TIME"),
            "SUB_TOD_TIME": ("TOD", "TIME", "TOD"),
            "SUB_TOD_TOD": ("TOD", "TOD", "TIME"),
            "SUB_DT_TIME": ("DT", "TIME", "DT"),
            "SUB_DT_DT": ("DT", "DT", "TIME"),
            "CONCAT_DATE_TOD": ("DATE", "TOD", "DT"),
        }
        if func in time_sigs:
            sig = time_sigs[func]
            if not arity(2):
                return ANY
            for k, (want, t) in enumerate(zip(sig[:2], a), 1):
                if t is ANY:
                    continue
                okk = _numeric(t) if want == "NUM" else _cat(t) == want
                if not okk:
                    bad(f"argument {k} must be {want}, got {_tname(t)}")
            return Elem(sig[2])
        return ANY  # pragma: no cover - every FUNCTIONS entry is handled above


def analyze(prog: A.Program) -> list[Issue]:
    return Analyzer(prog).run()
