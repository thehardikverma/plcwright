"""Links a parsed file: resolves every declared type (TYPE blocks, ARRAY, STRUCT,
enumerations, subranges, user FUNCTION_BLOCKs) into `types.Type` objects.

The result is cached on the Program, so the analyzer, the interpreter and the
safety linter's many probe runs all share one resolution."""

from __future__ import annotations

from typing import Any

from . import ast as A
from .stdlib import FB_CLASSES
from .types import (
    FBT,
    ArrayT,
    Elem,
    EnumT,
    EnumValue,
    StringT,
    StructT,
    SubrangeT,
    Type,
    TypeErrorST,
)

_SIMPLE_ELEM = {
    "BOOL",
    "SINT",
    "INT",
    "DINT",
    "LINT",
    "USINT",
    "UINT",
    "UDINT",
    "ULINT",
    "BYTE",
    "WORD",
    "DWORD",
    "LWORD",
    "REAL",
    "LREAL",
    "TIME",
    "LTIME",
    "DATE",
    "TOD",
    "DT",
}


class ResolveIssue:
    def __init__(self, line: int, col: int, code: str, message: str, severity: str = "ERROR"):
        self.line, self.col, self.code, self.message, self.severity = line, col, code, message, severity


class Model:
    def __init__(self, prog: A.Program):
        self.prog = prog
        self.issues: list[ResolveIssue] = []
        self.types: dict[str, Type] = {}
        self.enums: list[EnumT] = []
        self.enum_values: dict[str, list[EnumValue]] = {}
        self.fb_types: dict[str, FBT] = {n: FBT(n, std=c) for n, c in FB_CLASSES.items()}
        for n, pou in prog.function_blocks.items():
            self.fb_types[n] = FBT(n, pou=pou)
        self._resolving: list[str] = []
        for name in prog.types:
            self.named_type(name)
        # per-POU variable types: POU name -> {VAR -> Type}
        self.vars: dict[str, dict[str, Type]] = {}
        self.returns: dict[str, Type] = {}
        for pou in prog.pous():
            scope: dict[str, Type] = {}
            for d in pou.decls:
                scope[d.name] = self.decl_type(d)
            if pou.kind == "FUNCTION" and pou.return_spec is not None:
                rt = self.resolve(pou.return_spec, f"{pou.name} result")
                self.returns[pou.name] = rt
                scope.setdefault(pou.name, rt)
            self.vars[pou.name] = scope

    # ------------------------------------------------------------ helpers
    def issue(self, line, col, code, msg, severity="ERROR"):
        self.issues.append(ResolveIssue(line, col, code, msg, severity))

    def decl_type(self, d: A.VarDecl) -> Type:
        if d.spec is None:  # hand-built VarDecl (tests / tools): fall back to the name
            d.spec = A.NamedType(d.line, d.type_name)
        hint = f"{d.name}" if isinstance(d.spec, A.EnumSpec) else ""
        return self.resolve(d.spec, hint)

    def named_type(self, name: str) -> Type | None:
        if name in self.types:
            return self.types[name]
        td = self.prog.types.get(name)
        if td is None:
            return None
        if name in self._resolving:
            chain = " -> ".join([*self._resolving[self._resolving.index(name) :], name])
            raise TypeErrorST(f"recursive type definition: {chain}", td.line, td.spec.col)
        self._resolving.append(name)
        try:
            t = self._resolve_typedecl(td)
        except TypeErrorST as e:
            self.issue(e.line or td.line, e.col, "ST016", e.msg)
            t = Elem("INT")
            t.invalid = True  # type: ignore[attr-defined]  # the analyzer treats it as unknown (no cascades)
        finally:
            self._resolving.pop()
        self.types[name] = t
        return t

    def _resolve_typedecl(self, td: A.TypeDecl) -> Type:
        spec, init, name = td.spec, td.init, td.display or td.name
        if isinstance(spec, A.EnumSpec):
            return self._enum(name, spec, init)
        if isinstance(spec, A.StructSpec):
            return self._struct(name, spec, init)
        if isinstance(spec, A.ArraySpec):
            return self._array(spec, init, name)
        if isinstance(spec, A.SubrangeSpec):
            return self._subrange(name, spec, init)
        if isinstance(spec, A.StringType):
            return StringT(spec.length, init, spec.wide)
        if isinstance(spec, A.NamedType):
            base = self.resolve(spec)
            if init is None:
                return base
            if isinstance(base, Elem):
                return base.with_init(name, init)
            if isinstance(base, FBT):
                raise TypeErrorST("a function block type cannot be aliased with an initial value", td.line)
            raise TypeErrorST(f"an alias of {base.name} cannot have its own initial value", td.line)
        raise TypeErrorST("unsupported type declaration", td.line)  # pragma: no cover

    def resolve(self, spec: A.TypeSpec, hint: str = "") -> Type:
        try:
            return self._resolve(spec, hint)
        except TypeErrorST as e:
            self.issue(e.line or spec.line, e.col or spec.col, "ST016", e.msg)
            bad = Elem("INT")  # keeps the simulator running; the analyzer treats it as unknown
            bad.invalid = True  # type: ignore[attr-defined]
            return bad

    def _resolve(self, spec: A.TypeSpec, hint: str) -> Type:
        if isinstance(spec, A.NamedType):
            n = spec.name
            if n in _SIMPLE_ELEM:
                return Elem(n)
            if n in ("STRING", "WSTRING"):
                return StringT(None, wide=n == "WSTRING")
            if n in self.fb_types:
                return self.fb_types[n]
            t = self.named_type(n)
            if t is None:
                raise TypeErrorST(f"unknown or unsupported type {n}", spec.line, spec.col)
            return t
        if isinstance(spec, A.StringType):
            return StringT(spec.length, wide=spec.wide)
        if isinstance(spec, A.ArraySpec):
            return self._array(spec, None, "")
        if isinstance(spec, A.SubrangeSpec):
            return self._subrange(f"{spec.base}({hint})" if hint else spec.base, spec, None)
        if isinstance(spec, A.EnumSpec):
            return self._enum(hint or "anonymous enum", spec, None)
        if isinstance(spec, A.StructSpec):  # pragma: no cover - parser only allows STRUCT inside TYPE
            return self._struct(hint or "anonymous struct", spec, None)
        raise TypeErrorST("unsupported type", spec.line, spec.col)  # pragma: no cover

    def _enum(self, name: str, spec: A.EnumSpec, init) -> EnumT:
        t = EnumT(name, spec.values, init, spec.displays)
        self.enums.append(t)
        for v in t.values:
            self.enum_values.setdefault(v, []).append(t.members[v])
        if init is not None and not (
            (isinstance(init, A.Name) and init.name in t.members)
            or (isinstance(init, A.EnumLiteral) and init.value in t.members)
        ):
            raise TypeErrorST(f"initial value of {name} must be one of {', '.join(t.values)}", spec.line)
        return t

    def _struct(self, name: str, spec: A.StructSpec, init) -> StructT:
        fields: dict[str, Type] = {}
        inits: dict[str, Any] = {}
        displays: dict[str, str] = {}
        for d in spec.fields:
            if d.name in fields:
                raise TypeErrorST(f"field {d.display or d.name} is declared twice in {name}", d.line, d.col)
            ft = self.resolve(d.spec) if d.spec is not None else Elem(d.type_name)
            if isinstance(ft, FBT):
                raise TypeErrorST(
                    f"field {d.display or d.name}: function block instances inside a STRUCT are not supported "
                    "by matiec; declare the instance as a separate variable",
                    d.line,
                    d.col,
                )
            fields[d.name] = ft
            displays[d.name] = d.display or d.name
            if d.init is not None:
                inits[d.name] = d.init
        t = StructT(name, fields, inits, init)
        t.displays = displays
        return t

    def _array(self, spec: A.ArraySpec, init, name: str) -> ArrayT:
        dims = []
        for lo_e, hi_e in spec.dims:
            lo, hi = self.const_int(lo_e, "array bound"), self.const_int(hi_e, "array bound")
            if lo > hi:
                raise TypeErrorST(f"empty array range {lo}..{hi} (the lower bound comes first)", spec.line, spec.col)
            dims.append((lo, hi))
        elem = self.resolve(spec.elem)
        if isinstance(elem, FBT):
            raise TypeErrorST(
                "arrays of function block instances are not supported by matiec; declare separate instances",
                spec.line,
                spec.col,
            )
        t = ArrayT(dims, elem, init, name)
        if t.size > 1_000_000:
            raise TypeErrorST(f"array {t.name} is too large ({t.size} elements)", spec.line, spec.col)
        return t

    def _subrange(self, name: str, spec: A.SubrangeSpec, init) -> SubrangeT:
        lo, hi = self.const_int(spec.lo, "subrange bound"), self.const_int(spec.hi, "subrange bound")
        if lo > hi:
            raise TypeErrorST(f"empty subrange {lo}..{hi} (the lower bound comes first)", spec.line, spec.col)
        base = Elem(spec.base)
        for b in (lo, hi):
            if base.coerce(b) != b:
                raise TypeErrorST(f"subrange bound {b} does not fit in {spec.base}", spec.line, spec.col)
        return SubrangeT(name, base, lo, hi, init)

    def const_int(self, e: A.Expr, what: str) -> int:
        v = self.const_value(e)
        if isinstance(v, bool) or not isinstance(v, int):
            raise TypeErrorST(
                f"{what} must be an integer literal (matiec does not allow variables or constants here)",
                e.line,
                e.col,
            )
        return v

    def const_value(self, e: A.Expr):
        """Evaluate a constant expression (literals, enum values, + - * on literals); None if not constant."""
        if isinstance(e, A.Literal):
            return e.value
        if isinstance(e, A.Unary) and e.op == "-":
            v = self.const_value(e.operand)
            return -v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        if isinstance(e, A.Binary) and e.op in ("+", "-", "*"):
            a, b = self.const_value(e.left), self.const_value(e.right)
            if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool) and not isinstance(b, bool):
                return a + b if e.op == "+" else a - b if e.op == "-" else a * b
            return None
        if isinstance(e, A.EnumLiteral):
            return self.enum_literal(e)
        if isinstance(e, A.Name):
            vals = self.enum_values.get(e.name, [])
            return vals[0] if len(vals) == 1 else None
        if isinstance(e, A.ArrayInit):
            out: list = []
            for count, item in e.items:
                v = self.const_value(item) if item is not None else None
                out.extend([v] * (count if count is not None else 1))
            return out
        if isinstance(e, A.StructInit):
            return {k: self.const_value(v) for k, v in e.fields.items()}
        return None

    def enum_literal(self, e: A.EnumLiteral) -> EnumValue | None:
        t = self.types.get(e.type_name)
        if isinstance(t, EnumT) and e.value in t.members:
            return t.members[e.value]
        return None

    def fb_pou(self, type_name: str) -> A.POU | None:
        return self.prog.function_blocks.get(type_name)


def get_model(prog: A.Program) -> Model:
    m = getattr(prog, "_model", None)
    if m is None:
        m = Model(prog)
        prog._model = m  # type: ignore[attr-defined]
    return m
