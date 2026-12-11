"""Scan-cycle interpreter for IEC 61131-3 Structured Text.

One call to `scan(now_ms)` = one PLC scan: the program body runs top to
bottom once, using the current input values, and the outputs/locals keep
their values until the next scan (exactly like a real PLC).

User FUNCTION_BLOCK instances keep their own variables between calls;
FUNCTIONs start from their declared initial values on every call."""

from __future__ import annotations

from typing import Any

from . import ast as A
from .model import get_model
from .parser import STSyntaxError, parse_expression
from .stdlib import (
    FB_CLASSES,
    FUNCTIONS,
    SHIFT_FUNCTIONS,
    FunctionBlock,
    FunctionError,
    convert,
    is_conversion,
    order_args,
    shift,
)
from .types import (
    FBT,
    INT_TYPES,
    ArrayT,
    Elem,
    EnumValue,
    STArray,
    STStruct,
    STValueError,
    SubrangeT,
    Type,
    apply_init,
    to_python,
)

MAX_LOOP_ITERATIONS = 10_000
MAX_CALL_DEPTH = 64

__all__ = ["INT_TYPES", "MAX_LOOP_ITERATIONS", "Interpreter", "STRuntimeError", "UserFB", "default_value"]


class STRuntimeError(Exception):
    def __init__(self, msg, line=0):
        super().__init__(f"line {line}: {msg}" if line else msg)
        self.msg, self.line = msg, line


class _ExitLoop(Exception):
    pass


class _ContinueLoop(Exception):
    pass


class _Return(Exception):
    pass


def default_value(type_name: str):
    """Default value of an elementary type given by name (kept for backwards compatibility)."""
    if type_name == "BOOL":
        return False
    if type_name in ("REAL", "LREAL"):
        return 0.0
    if type_name in ("STRING", "WSTRING"):
        return ""
    return 0  # INT-likes and TIME (ms)


class Frame:
    __slots__ = ("pou", "types", "vars")

    def __init__(self, vars_: dict, types: dict, pou: A.POU | None):
        self.vars, self.types, self.pou = vars_, types, pou


class UserFB(FunctionBlock):
    """An instance of a user-defined FUNCTION_BLOCK: its own persistent variables."""

    def __init__(self, pou: A.POU, types: dict):
        self.pou = pou
        self.types = types
        self.vars: dict[str, Any] = {}
        self.calls = 0
        self.INPUTS = {d.name: None for d in pou.decls if d.section in ("VAR_INPUT", "VAR_IN_OUT")}
        self.OUTPUTS = {d.name: None for d in pou.decls if d.section == "VAR_OUTPUT"}
        self.params = [d for d in pou.decls if d.section in ("VAR_INPUT", "VAR_IN_OUT")]
        self.in_outs = {d.name for d in pou.decls if d.section == "VAR_IN_OUT"}
        self.temps = [d for d in pou.decls if d.section == "VAR_TEMP"]

    @property
    def type_name(self) -> str:
        return self.pou.name

    def members(self):
        return set(self.vars)

    def get_member(self, name: str):
        return self.vars[name]

    def set_member(self, name: str, value) -> None:
        self.vars[name] = self.types[name].coerce(value)

    def snapshot(self):
        return {k: to_python(self.vars[k]) for k in [*self.INPUTS, *self.OUTPUTS] if k in self.vars}

    def execute(self, now_ms: int):  # pragma: no cover - user FBs run through Interpreter.call_fb
        raise NotImplementedError("user function blocks are executed by the Interpreter")

    def __repr__(self) -> str:
        return f"<{self.pou.name} instance>"


def _store(t: Type, value, line: int):
    try:
        return t.coerce(value)
    except STValueError as e:
        raise STRuntimeError(str(e), line) from None
    except (TypeError, ValueError):
        raise STRuntimeError(f"cannot store {value!r} in a {t.name}", line) from None


class Interpreter:
    def __init__(self, program: A.Program):
        self.program = program
        self.model = get_model(program)
        self.vars: dict = {}
        self.types: dict = self.model.vars[program.name]
        self.now_ms = 0
        self.scan_count = 0
        self._depth = 0
        self._frame = Frame(self.vars, self.types, program)
        self._empty = Frame({}, {}, None)
        self._stmt: dict[type, Any] = {
            A.Assign: self._exec_assign,
            A.FBCall: self.call_fb,
            A.If: self._exec_if,
            A.Case: self._exec_case,
            A.For: self._exec_for,
            A.While: self._exec_while,
            A.Repeat: self._exec_repeat,
            A.Exit: self._exec_exit,
            A.Continue: self._exec_continue,
            A.Return: self._exec_return,
        }
        self._expr: dict[type, Any] = {
            A.Literal: lambda e, f: e.value,
            A.Name: self._eval_name,
            A.Binary: self._eval_binary,
            A.Unary: self._eval_unary,
            A.Member: self._eval_member,
            A.Call: self._eval_call,
            A.Index: self._eval_index,
            A.FieldAccess: self._eval_field,
            A.EnumLiteral: self._eval_enum_literal,
        }
        self._init_decls(self._frame, program.decls)

    # ------------------------------------------------------------ setup
    def _new_instance(self, t: FBT):
        if t.std is not None:
            return t.std()
        assert t.pou is not None
        inst = UserFB(t.pou, self.model.vars[t.pou.name])
        self._init_decls(Frame(inst.vars, inst.types, t.pou), t.pou.decls)
        return inst

    def _init_decls(self, frame: Frame, decls, keep: set | None = None):
        for d in decls:
            if keep is not None and d.name in keep:
                continue
            t = frame.types[d.name]
            frame.vars[d.name] = self._initial(t, d.init, frame, d.line)

    def _initial(self, t: Type, init, frame: Frame, line: int):
        if isinstance(t, FBT):
            return self._new_instance(t)
        try:
            v = t.default(lambda e: self.eval_init(e, self._empty))
            if init is not None:
                v = apply_init(t, v, self.eval_init(init, frame))
            return v
        except STValueError as e:
            raise STRuntimeError(str(e), line) from None
        except (TypeError, ValueError):
            raise STRuntimeError(f"bad initial value for a {t.name}", line) from None

    def eval_init(self, e, frame: Frame):
        if isinstance(e, A.ArrayInit):
            out: list = []
            for count, item in e.items:
                v = self.eval_init(item, frame) if item is not None else None
                if v is None:
                    raise STRuntimeError("empty repeat item in array initialiser", e.line)
                out.extend([v] * (count if count is not None else 1))
            return out
        if isinstance(e, A.StructInit):
            return {k: self.eval_init(v, frame) for k, v in e.fields.items()}
        return self.eval(e, frame)

    # ------------------------------------------------------------ public API
    def set(self, name: str, value):
        name = name.upper()
        if name in self.vars and name in self.types:
            t = self.types[name]
            if isinstance(t, FBT):
                raise KeyError(name)
            self.vars[name] = _store(t, value, 0)
            return
        if not any(c in name for c in ".["):
            raise KeyError(name)
        try:
            e = parse_expression(name)
        except STSyntaxError:
            raise KeyError(name) from None
        root = A.root_name(e)
        if root is None or root not in self.vars:
            raise KeyError(name)
        target = A.Target(e.base, e.member) if isinstance(e, A.Member) else A.Target(root, None, e)
        try:
            self.assign(target, value, 0)
        except STRuntimeError as err:
            raise KeyError(f"{name}: {err.msg}") from None

    def get(self, name: str):
        name = name.upper()
        v = self.vars.get(name, _MISSING)
        if v is not _MISSING and not isinstance(v, FunctionBlock):
            return v
        try:
            e = parse_expression(name)
        except STSyntaxError:
            raise KeyError(name) from None
        if A.root_name(e) not in self.vars:
            raise KeyError(name)
        try:
            return self.eval(e, self._frame)
        except STRuntimeError as err:
            raise KeyError(f"{name}: {err.msg}") from None

    def scan(self, now_ms: int | None = None):
        if now_ms is not None:
            self.now_ms = now_ms
        try:  # noqa: SIM105 - try/except is cheaper than contextlib.suppress in the scan loop
            self.exec_block(self.program.body, self._frame)
        except (_Return, _ExitLoop, _ContinueLoop):
            pass
        self.scan_count += 1

    def warm_restart(self):
        """Power cycle with retentive memory: RETAIN variables keep their values, everything else re-initialises."""
        keep = {d.name for d in self.program.decls if d.retain}
        self._init_decls(self._frame, self.program.decls, keep)

    def cold_restart(self):
        """Power cycle without retentive memory: every variable re-initialises."""
        self._init_decls(self._frame, self.program.decls)

    def snapshot(self, sections=("VAR_INPUT", "VAR_OUTPUT")) -> dict:
        return {
            d.name: to_python(self.vars[d.name])
            for d in self.program.decls
            if d.section in sections and not isinstance(self.vars[d.name], FunctionBlock)
        }

    # ------------------------------------------------------------ statements
    def exec_block(self, stmts, frame: Frame | None = None):
        frame = frame or self._frame
        disp = self._stmt
        for s in stmts:
            disp[type(s)](s, frame)

    def exec_stmt(self, s, frame: Frame | None = None):
        self._stmt[type(s)](s, frame or self._frame)

    def _exec_assign(self, s: A.Assign, frame: Frame):
        self.assign(s.target, self.eval(s.value, frame), s.line, frame)

    def _exec_if(self, s: A.If, frame: Frame):
        for cond, body in s.branches:
            if self.truth(self.eval(cond, frame), s.line):
                self.exec_block(body, frame)
                return
        if s.else_body:
            self.exec_block(s.else_body, frame)

    def _case_labels(self, s: A.Case):
        resolved = getattr(s, "_labels", None)
        if resolved is None:
            resolved = []
            for b in s.branches:
                pairs = [(self._label(lo, b.line), self._label(hi, b.line)) for lo, hi in b.labels]
                resolved.append(pairs)
            s._labels = resolved  # type: ignore[attr-defined]
        return resolved

    def _label(self, v, line):
        if isinstance(v, int):
            return v
        if "#" in v:
            tname, val = v.split("#", 1)
            ev = self.model.enum_literal(A.EnumLiteral(line, tname, val))
            if ev is None:
                raise STRuntimeError(f"unknown enumeration value {v} in CASE label", line)
            return ev
        cands = self.model.enum_values.get(v, [])
        if len(cands) != 1:
            what = "ambiguous" if cands else "unknown"
            raise STRuntimeError(f"{what} CASE label {v}", line)
        return cands[0]

    def _exec_case(self, s: A.Case, frame: Frame):
        sel = self.eval(s.selector, frame)
        for b, pairs in zip(s.branches, self._case_labels(s)):
            for lo, hi in pairs:
                if lo == sel or (lo != hi and lo <= sel <= hi):
                    self.exec_block(b.body, frame)
                    return
        if s.else_body:
            self.exec_block(s.else_body, frame)

    def _exec_for(self, s: A.For, frame: Frame):
        start, end = self.eval(s.start, frame), self.eval(s.end, frame)
        step = self.eval(s.step, frame) if s.step is not None else 1
        if step == 0:
            raise STRuntimeError("FOR loop with step 0 never ends", s.line)
        if s.var not in frame.types:
            raise STRuntimeError(f"loop variable {s.var} is not declared", s.line)
        t = frame.types[s.var]
        vars_ = frame.vars
        vars_[s.var] = _store(t, start, s.line)
        n = 0
        try:
            while (vars_[s.var] <= end) if step > 0 else (vars_[s.var] >= end):
                try:  # noqa: SIM105
                    self.exec_block(s.body, frame)
                except _ContinueLoop:
                    pass
                nxt = vars_[s.var] + step
                vars_[s.var] = _store(t, nxt, s.line)
                if vars_[s.var] != nxt:  # wrapped around the type's range: would loop forever on a PLC
                    raise STRuntimeError(f"FOR loop variable {s.var} overflowed its type", s.line)
                n += 1
                if n > MAX_LOOP_ITERATIONS:
                    raise STRuntimeError("FOR loop exceeded the watchdog limit", s.line)
        except _ExitLoop:
            pass

    def _exec_while(self, s: A.While, frame: Frame):
        n = 0
        try:
            while self.truth(self.eval(s.cond, frame), s.line):
                try:  # noqa: SIM105
                    self.exec_block(s.body, frame)
                except _ContinueLoop:
                    pass
                n += 1
                if n > MAX_LOOP_ITERATIONS:
                    raise STRuntimeError("WHILE loop never ended within one scan (PLC watchdog would trip)", s.line)
        except _ExitLoop:
            pass

    def _exec_repeat(self, s: A.Repeat, frame: Frame):
        n = 0
        try:
            while True:
                try:  # noqa: SIM105
                    self.exec_block(s.body, frame)
                except _ContinueLoop:
                    pass
                n += 1
                if self.truth(self.eval(s.cond, frame), s.line):
                    break
                if n > MAX_LOOP_ITERATIONS:
                    raise STRuntimeError("REPEAT loop never ended within one scan (PLC watchdog would trip)", s.line)
        except _ExitLoop:
            pass

    def _exec_exit(self, s, frame):
        raise _ExitLoop()

    def _exec_continue(self, s, frame):
        raise _ContinueLoop()

    def _exec_return(self, s, frame):
        raise _Return()

    def truth(self, v, line):
        if not isinstance(v, bool):
            raise STRuntimeError(f"condition must be BOOL, got {v!r}", line)
        return v

    # ------------------------------------------------------------ assignment
    def assign(self, target: A.Target, value, line, frame: Frame | None = None):
        frame = frame or self._frame
        name = target.name
        if name not in frame.vars:
            raise STRuntimeError(f"variable {name} is not declared", line)
        if target.access is not None:
            self._assign_access(target.access, value, line, frame)
            return
        if target.member:
            self._set_member(frame.vars[name], name, target.member, value, line)
            return
        t = frame.types.get(name)
        if isinstance(frame.vars[name], FunctionBlock) or isinstance(t, FBT):
            raise STRuntimeError(f"cannot assign to function block instance {name}", line)
        frame.vars[name] = _store(t, value, line) if t is not None else value

    def _set_member(self, obj, path: str, member: str, value, line):
        if isinstance(obj, STStruct):
            ft = obj.type.fields.get(member)
            if ft is None:
                raise STRuntimeError(f"{obj.type.name} has no field {member}", line)
            obj.values[member] = _store(ft, value, line)
        elif isinstance(obj, UserFB):
            if member not in obj.INPUTS:
                raise STRuntimeError(f"{path}.{member} is not an input of {obj.pou.name}; it cannot be written", line)
            obj.vars[member] = _store(obj.types[member], value, line)
        elif isinstance(obj, FunctionBlock):
            if member not in obj.members():
                raise STRuntimeError(f"{path}.{member} is not a valid member", line)
            obj.set_member(member, value)
        else:
            raise STRuntimeError(f"{path} has no member {member} (it is not a STRUCT or function block)", line)

    def _assign_access(self, e: A.Expr, value, line, frame: Frame):
        if isinstance(e, A.Index):
            arr = self.eval(e.obj, frame)
            if not isinstance(arr, STArray):
                raise STRuntimeError(f"{A.format_expr(e.obj)} is not an array", line)
            off = self._offset(arr, e, frame)
            arr.data[off] = _store(arr.type.elem, value, line)
        elif isinstance(e, (A.FieldAccess, A.Member)):
            obj = self.eval(e.obj, frame) if isinstance(e, A.FieldAccess) else frame.vars.get(e.base)
            path = A.format_expr(e.obj) if isinstance(e, A.FieldAccess) else e.base
            self._set_member(obj, path, e.member, value, line)
        elif isinstance(e, A.Name):
            self.assign(A.Target(e.name), value, line, frame)
        else:  # pragma: no cover - parser only builds the forms above
            raise STRuntimeError("invalid assignment target", line)

    def _offset(self, arr: STArray, e: A.Index, frame: Frame) -> int:
        idx = []
        for i in e.indices:
            v = self.eval(i, frame)
            if isinstance(v, bool) or not isinstance(v, int):
                raise STRuntimeError(f"array index must be an integer, got {v!r}", e.line)
            idx.append(v)
        try:
            return arr.offset(idx)
        except IndexError as err:
            raise STRuntimeError(f"{A.format_expr(e.obj)}[{', '.join(map(str, idx))}]: {err}", e.line) from None

    # ------------------------------------------------------------ calls
    def call_fb(self, s: A.FBCall, frame: Frame | None = None):
        frame = frame or self._frame
        fb = frame.vars.get(s.instance)
        if not isinstance(fb, FunctionBlock):
            pou = self.program.functions.get(s.instance)
            if pou is not None and s.instance not in frame.vars:
                outs = dict(s.outputs)
                self.call_function(pou, s.positional, s.inputs, outs, frame, s.line)
                return
            raise STRuntimeError(f"{s.instance} is not a function block instance", s.line)
        if isinstance(fb, UserFB):
            self._call_user_fb(fb, s, frame)
            return
        if len(s.positional) > len(fb.INPUTS):
            raise STRuntimeError(f"{type(fb).__name__} takes at most {len(fb.INPUTS)} inputs", s.line)
        for p, e in zip(fb.INPUTS, s.positional):
            setattr(fb, p, self.eval(e, frame))
        for p, e in s.inputs.items():
            if p not in fb.INPUTS:
                raise STRuntimeError(f"{type(fb).__name__} has no input {p}", s.line)
            setattr(fb, p, self.eval(e, frame))
        fb.execute(self.now_ms)
        fb.calls += 1
        for p, tgt in s.outputs.items():
            if p not in fb.OUTPUTS:
                raise STRuntimeError(f"{type(fb).__name__} has no output {p}", s.line)
            self.assign(tgt, getattr(fb, p), s.line, frame)

    def _bind_params(self, params, in_outs, positional, named, frame, line, owner, setter):
        """Assign call arguments; returns [(param, Target)] for VAR_IN_OUT copy-back."""
        back = []
        if len(positional) > len(params):
            raise STRuntimeError(f"{owner} takes at most {len(params)} input(s), got {len(positional)}", line)
        pairs = [(d.name, e) for d, e in zip(params, positional)] + list(named.items())
        names = {d.name for d in params}
        for p, e in pairs:
            if p not in names:
                raise STRuntimeError(f"{owner} has no input {p}", line)
            setter(p, self.eval(e, frame))
            if p in in_outs:
                root = A.root_name(e)
                if root is None:
                    raise STRuntimeError(f"VAR_IN_OUT {p} of {owner} needs a variable, not an expression", line)
                tgt = A.Target(e.base, e.member) if isinstance(e, A.Member) else A.Target(root, None, e)
                if isinstance(e, A.Name):
                    tgt = A.Target(e.name)
                back.append((p, tgt))
        return back

    def _enter(self, line):
        self._depth += 1
        if self._depth > MAX_CALL_DEPTH:
            self._depth = 0
            raise STRuntimeError("calls are nested too deeply (recursion is not allowed in IEC 61131-3)", line)

    def _call_user_fb(self, fb: UserFB, s: A.FBCall, frame: Frame):
        line = s.line

        def setter(p, v):
            fb.vars[p] = _store(fb.types[p], v, line)

        back = self._bind_params(fb.params, fb.in_outs, s.positional, s.inputs, frame, line, fb.pou.name, setter)
        inner = Frame(fb.vars, fb.types, fb.pou)
        for d in fb.temps:
            fb.vars[d.name] = self._initial(fb.types[d.name], d.init, inner, d.line)
        self._enter(line)
        try:
            self.exec_block(fb.pou.body, inner)
        except _Return:
            pass
        finally:
            self._depth -= 1
        fb.calls += 1
        for p, tgt in back:
            self.assign(tgt, fb.vars[p], line, frame)
        for p, tgt in s.outputs.items():
            if p not in fb.OUTPUTS:
                raise STRuntimeError(f"{fb.pou.name} has no output {p}", line)
            self.assign(tgt, fb.vars[p], line, frame)

    def call_function(self, pou: A.POU, positional, named, outputs, frame: Frame, line: int):
        types = self.model.vars[pou.name]
        fvars: dict = {}
        inner = Frame(fvars, types, pou)
        self._init_decls(inner, pou.decls)
        rt = self.model.returns.get(pou.name)
        if rt is not None:
            fvars[pou.name] = self._initial(rt, None, inner, line)
        params = [d for d in pou.decls if d.section in ("VAR_INPUT", "VAR_IN_OUT")]
        in_outs = {d.name for d in params if d.section == "VAR_IN_OUT"}

        def setter(p, v):
            fvars[p] = _store(types[p], v, line)

        back = self._bind_params(params, in_outs, positional, named, frame, line, pou.name, setter)
        self._enter(line)
        try:
            self.exec_block(pou.body, inner)
        except _Return:
            pass
        finally:
            self._depth -= 1
        for p, tgt in back:
            self.assign(tgt, fvars[p], line, frame)
        for p, tgt in outputs.items():
            d = pou.decl(p)
            if d is None or d.section != "VAR_OUTPUT":
                raise STRuntimeError(f"{pou.name} has no output {p}", line)
            self.assign(tgt, fvars[p], line, frame)
        return fvars.get(pou.name)

    # ------------------------------------------------------------ expressions
    def eval(self, e, frame: Frame | None = None):
        try:
            fn = self._expr[type(e)]
        except KeyError:
            raise STRuntimeError(f"cannot evaluate {type(e).__name__}", getattr(e, "line", 0)) from None
        return fn(e, frame or self._frame)

    def _eval_name(self, e: A.Name, frame: Frame):
        v = frame.vars.get(e.name, _MISSING)
        if v is _MISSING:
            cands = self.model.enum_values.get(e.name)
            if cands and len(cands) == 1:
                return cands[0]
            if cands:
                raise STRuntimeError(
                    f"{e.name} is ambiguous: it is a value of {', '.join(c.enum.name for c in cands)}; "
                    f"write it as {cands[0].enum.name}#{e.name}",
                    e.line,
                )
            raise STRuntimeError(f"variable {e.name} is not declared", e.line)
        if isinstance(v, FunctionBlock):
            raise STRuntimeError(f"{e.name} is a function block; use {e.name}.Q", e.line)
        return v

    def _eval_enum_literal(self, e: A.EnumLiteral, frame: Frame):
        v = self.model.enum_literal(e)
        if v is None:
            raise STRuntimeError(f"{e.type_name}#{e.value} is not a known enumeration value", e.line)
        return v

    def _get_member(self, obj, path, member, line):
        if isinstance(obj, STStruct):
            try:
                return obj.values[member]
            except KeyError:
                raise STRuntimeError(f"{obj.type.name} has no field {member}", line) from None
        if isinstance(obj, UserFB):
            if member not in obj.vars:
                raise STRuntimeError(f"{obj.pou.name} has no member {member}", line)
            return obj.vars[member]
        if isinstance(obj, FunctionBlock):
            if member not in obj.members():
                raise STRuntimeError(f"{type(obj).__name__} has no member {member}", line)
            return getattr(obj, member)
        raise STRuntimeError(f"{path} is not a function block instance or STRUCT", line)

    def _eval_member(self, e: A.Member, frame: Frame):
        obj = frame.vars.get(e.base, _MISSING)
        if obj is _MISSING:
            raise STRuntimeError(f"variable {e.base} is not declared", e.line)
        return self._get_member(obj, e.base, e.member, e.line)

    def _eval_field(self, e: A.FieldAccess, frame: Frame):
        return self._get_member(self.eval(e.obj, frame), A.format_expr(e.obj), e.member, e.line)

    def _eval_index(self, e: A.Index, frame: Frame):
        arr = self.eval(e.obj, frame)
        if not isinstance(arr, STArray):
            raise STRuntimeError(f"{A.format_expr(e.obj)} is not an array", e.line)
        return arr.data[self._offset(arr, e, frame)]

    def _eval_unary(self, e: A.Unary, frame: Frame):
        v = self.eval(e.operand, frame)
        if e.op == "NOT":
            return (not v) if isinstance(v, bool) else ~v
        return -v

    def _eval_binary(self, e: A.Binary, frame: Frame):
        op = e.op
        l = self.eval(e.left, frame)
        r = self.eval(e.right, frame)
        if op == "AND":
            return (l and r) if isinstance(l, bool) and isinstance(r, bool) else (l & r)
        if op == "OR":
            return (l or r) if isinstance(l, bool) and isinstance(r, bool) else (l | r)
        if op == "XOR":
            return (l != r) if isinstance(l, bool) else (l ^ r)
        try:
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
                try:
                    res = float(l) ** float(r)
                except (ZeroDivisionError, OverflowError):
                    raise STRuntimeError(f"{l} ** {r} is undefined", e.line) from None
                if isinstance(res, complex):
                    raise STRuntimeError(f"{l} ** {r} has no real result", e.line)
                return res
        except TypeError:
            raise STRuntimeError(f"cannot apply '{op}' to {l!r} and {r!r}", e.line) from None
        raise STRuntimeError(f"unknown operator {op}", e.line)  # pragma: no cover

    def _eval_call(self, e: A.Call, frame: Frame):
        func = e.func
        pou = self.program.functions.get(func)
        if pou is not None:
            return self.call_function(pou, e.args, e.named, e.outputs, frame, e.line)
        args = [self.eval(a, frame) for a in e.args]
        if e.named:
            try:
                args = order_args(func, args, {k: self.eval(v, frame) for k, v in e.named.items()})
            except KeyError as k:
                raise STRuntimeError(f"{func} has no parameter {k.args[0]}", e.line) from None
            if any(a is None for a in args):
                raise STRuntimeError(f"missing argument in call to {func}", e.line)
        try:
            if is_conversion(func):
                if len(args) != 1:
                    raise STRuntimeError(f"{func} takes exactly one argument", e.line)
                return convert(func, args[0])
            if func in SHIFT_FUNCTIONS:
                if len(args) != 2:
                    raise STRuntimeError(f"{func} takes two arguments (IN, N)", e.line)
                return shift(func, args[0], args[1], self._bit_width(e.args[0] if e.args else e.named["IN"], frame))
            f = FUNCTIONS.get(func)
            if f is None:
                v = frame.vars.get(func)
                if isinstance(v, FunctionBlock):
                    raise STRuntimeError(f"function block {func} must be called as a statement: {func}(...);", e.line)
                raise STRuntimeError(f"unknown function {func}", e.line)
            return f(*args)
        except FunctionError as err:
            raise STRuntimeError(str(err), e.line) from None
        except TypeError:
            raise STRuntimeError(f"wrong number or type of arguments for {func}", e.line) from None

    def _bit_width(self, e, frame: Frame) -> int:
        """Bit width of a shift operand: from its declared type, else 32 (DWORD)."""
        if isinstance(e, A.Literal) and e.typed:
            return Elem(e.typed).bits if e.typed in INT_TYPES else 32
        if isinstance(e, A.Name):
            t = frame.types.get(e.name)
            if isinstance(t, (Elem, SubrangeT)):
                return t.bits if t.bits > 1 else 32
        if isinstance(e, A.Index):
            arr = self.eval(e.obj, frame)
            if isinstance(arr, STArray) and isinstance(arr.type.elem, (Elem, SubrangeT)):
                return arr.type.elem.bits
        if isinstance(e, A.Call) and is_conversion(e.func):
            dst = e.func.rsplit("_TO_", 1)[1]
            if dst in INT_TYPES:
                return Elem(dst).bits
        return 32


_MISSING = object()

# Re-exported for older imports (`from plcwright.st.interpreter import ...`).
__all__ += ["FB_CLASSES", "ArrayT", "EnumValue"]
