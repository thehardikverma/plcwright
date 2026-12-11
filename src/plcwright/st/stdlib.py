"""IEC 61131-3 standard function blocks and functions used by the simulator.

Timers work on the interpreter's simulated clock (milliseconds), so a 2 s
TON really takes 2 s of *simulated* time, independent of the PC's speed."""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from typing import Any


class FunctionBlock:
    """Base class of the standard function blocks (and of user FB instances, see interpreter.UserFB)."""

    INPUTS: dict = {}
    OUTPUTS: dict = {}

    def __init__(self):
        for k, v in {**self.INPUTS, **self.OUTPUTS}.items():
            setattr(self, k, v)
        self.calls = 0

    def __getattr__(self, name: str) -> Any:  # declared dynamically from INPUTS/OUTPUTS
        raise AttributeError(name)

    def members(self):
        return set(self.INPUTS) | set(self.OUTPUTS)

    def execute(self, now_ms: int):  # pragma: no cover - abstract
        raise NotImplementedError

    def snapshot(self):
        return {k: getattr(self, k) for k in list(self.INPUTS) + list(self.OUTPUTS)}

    def get_member(self, name: str):
        return getattr(self, name)

    def set_member(self, name: str, value) -> None:
        setattr(self, name, value)

    @property
    def type_name(self) -> str:
        return type(self).__name__


class TON(FunctionBlock):
    """On-delay: Q goes TRUE after IN has been TRUE for PT."""

    INPUTS = {"IN": False, "PT": 0}
    OUTPUTS = {"Q": False, "ET": 0}

    def __init__(self):
        super().__init__()
        self._start = None

    def execute(self, now_ms):
        if not self.IN:
            self._start = None
            self.Q, self.ET = False, 0
            return
        if self._start is None:
            self._start = now_ms
        self.ET = min(now_ms - self._start, self.PT)
        self.Q = self.ET >= self.PT


class TOF(FunctionBlock):
    """Off-delay: Q follows IN rising, stays TRUE for PT after IN falls."""

    INPUTS = {"IN": False, "PT": 0}
    OUTPUTS = {"Q": False, "ET": 0}

    def __init__(self):
        super().__init__()
        self._start = None

    def execute(self, now_ms):
        if self.IN:
            self._start = None
            self.Q, self.ET = True, 0
            return
        if not self.Q:
            self.ET = 0 if self._start is None else self.PT
            return
        if self._start is None:
            self._start = now_ms
        self.ET = min(now_ms - self._start, self.PT)
        if self.ET >= self.PT:
            self.Q = False


class TP(FunctionBlock):
    """Pulse: Q is TRUE for exactly PT after a rising edge of IN."""

    INPUTS = {"IN": False, "PT": 0}
    OUTPUTS = {"Q": False, "ET": 0}

    def __init__(self):
        super().__init__()
        self._start = None
        self._prev = False

    def execute(self, now_ms):
        if self._start is None and self.IN and not self._prev:
            self._start = now_ms
        if self._start is not None:
            self.ET = min(now_ms - self._start, self.PT)
            if self.ET >= self.PT:
                self.Q = False
                if not self.IN:
                    self._start = None
                    self.ET = 0
            else:
                self.Q = True
        else:
            self.Q, self.ET = False, 0
        self._prev = bool(self.IN)


class R_TRIG(FunctionBlock):
    INPUTS = {"CLK": False}
    OUTPUTS = {"Q": False}

    def __init__(self):
        super().__init__()
        self._m = False

    def execute(self, now_ms):
        self.Q = bool(self.CLK) and not self._m
        self._m = bool(self.CLK)


class F_TRIG(FunctionBlock):
    INPUTS = {"CLK": False}
    OUTPUTS = {"Q": False}

    def __init__(self):
        super().__init__()
        self._m = False

    def execute(self, now_ms):
        self.Q = (not self.CLK) and self._m
        self._m = bool(self.CLK)


class CTU(FunctionBlock):
    INPUTS = {"CU": False, "R": False, "PV": 0}
    OUTPUTS = {"Q": False, "CV": 0}

    def __init__(self):
        super().__init__()
        self._prev = False

    def execute(self, now_ms):
        if self.R:
            self.CV = 0
        elif self.CU and not self._prev:
            self.CV += 1
        self._prev = bool(self.CU)
        self.Q = self.CV >= self.PV


class CTD(FunctionBlock):
    INPUTS = {"CD": False, "LD": False, "PV": 0}
    OUTPUTS = {"Q": False, "CV": 0}

    def __init__(self):
        super().__init__()
        self._prev = False

    def execute(self, now_ms):
        if self.LD:
            self.CV = self.PV
        elif self.CD and not self._prev:
            self.CV -= 1
        self._prev = bool(self.CD)
        self.Q = self.CV <= 0


class CTUD(FunctionBlock):
    INPUTS = {"CU": False, "CD": False, "R": False, "LD": False, "PV": 0}
    OUTPUTS = {"QU": False, "QD": False, "CV": 0}

    def __init__(self):
        super().__init__()
        self._pu = self._pd = False

    def execute(self, now_ms):
        if self.R:
            self.CV = 0
        elif self.LD:
            self.CV = self.PV
        else:
            if self.CU and not self._pu:
                self.CV += 1
            if self.CD and not self._pd:
                self.CV -= 1
        self._pu, self._pd = bool(self.CU), bool(self.CD)
        self.QU = self.CV >= self.PV
        self.QD = self.CV <= 0


class SR(FunctionBlock):
    """Set-dominant bistable."""

    INPUTS = {"S1": False, "R": False}
    OUTPUTS = {"Q1": False}
    Q1: bool

    def execute(self, now_ms):
        self.Q1 = bool(self.S1) or (not self.R and self.Q1)


class RS(FunctionBlock):
    """Reset-dominant bistable (preferred for motor latches)."""

    INPUTS = {"S": False, "R1": False}
    OUTPUTS = {"Q1": False}
    Q1: bool

    def execute(self, now_ms):
        self.Q1 = (not self.R1) and (bool(self.S) or self.Q1)


FB_CLASSES = {c.__name__: c for c in (TON, TOF, TP, R_TRIG, F_TRIG, CTU, CTD, CTUD, SR, RS)}
TIMER_TYPES = {"TON", "TOF", "TP"}

# IEC types of the standard FB parameters (used by the analyzer).
FB_PARAM_TYPES = {
    "TON": {"IN": "BOOL", "PT": "TIME", "Q": "BOOL", "ET": "TIME"},
    "TOF": {"IN": "BOOL", "PT": "TIME", "Q": "BOOL", "ET": "TIME"},
    "TP": {"IN": "BOOL", "PT": "TIME", "Q": "BOOL", "ET": "TIME"},
    "R_TRIG": {"CLK": "BOOL", "Q": "BOOL"},
    "F_TRIG": {"CLK": "BOOL", "Q": "BOOL"},
    "CTU": {"CU": "BOOL", "R": "BOOL", "PV": "INT", "Q": "BOOL", "CV": "INT"},
    "CTD": {"CD": "BOOL", "LD": "BOOL", "PV": "INT", "Q": "BOOL", "CV": "INT"},
    "CTUD": {
        "CU": "BOOL",
        "CD": "BOOL",
        "R": "BOOL",
        "LD": "BOOL",
        "PV": "INT",
        "QU": "BOOL",
        "QD": "BOOL",
        "CV": "INT",
    },
    "SR": {"S1": "BOOL", "R": "BOOL", "Q1": "BOOL"},
    "RS": {"S": "BOOL", "R1": "BOOL", "Q1": "BOOL"},
}


# ------------------------------------------------------------------ functions
class FunctionError(Exception):
    """A standard function was called with values it cannot handle (domain errors, bad index...)."""


def _real_to_int(x: float, unsigned: bool = False) -> int:
    """matiec REAL -> integer conversion: round to nearest, ties to even (2.5 -> 2, 3.5 -> 4, -2.5 -> -2).

    Mirrors lib/C/iec_std_lib.h (__preal_to_sint / __real_round). Unsigned and
    bit-string targets clamp negative values to 0 instead of wrapping."""
    if not math.isfinite(x):
        raise FunctionError(f"cannot convert {x} to an integer")
    if unsigned and x < 0:
        return 0
    return round(x)


def _math(fn: Callable[[float], float], name: str) -> Callable[[float], float]:
    def f(x):
        try:
            return fn(float(x))
        except (ValueError, OverflowError):
            raise FunctionError(f"{name}({x}) is outside the function's domain") from None

    return f


def _expt(a, b):
    try:
        r = float(a) ** b
    except (ZeroDivisionError, OverflowError):
        raise FunctionError(f"EXPT({a}, {b}) is undefined") from None
    if isinstance(r, complex):
        raise FunctionError(f"EXPT({a}, {b}) has no real result")
    return r


def _mux(k, *a):
    k = int(k)
    if not 0 <= k < len(a):
        raise FunctionError(f"MUX selector K={k} is out of range 0..{len(a) - 1}")
    return a[k]


def _div(a, b):
    if b == 0:
        raise FunctionError("division by zero")
    if isinstance(a, int) and isinstance(b, int):
        q = abs(a) // abs(b)
        return q if (a >= 0) == (b >= 0) else -q
    return a / b


def _mod(a, b):
    if b == 0:
        raise FunctionError("MOD by zero")
    return a - b * int(a / b)


def _chain(op):
    def f(*a):
        return all(op(x, y) for x, y in itertools.pairwise(a))

    return f


def _pos(n, what: str) -> int:
    n = int(n)
    if n < 0:
        raise FunctionError(f"{what} must not be negative (got {n})")
    return n


def _left(s, n):
    return s[: _pos(n, "LEFT length L")]


def _right(s, n):
    n = _pos(n, "RIGHT length L")
    return s[len(s) - n :] if n else ""


def _mid(s, n, p):
    n, p = _pos(n, "MID length L"), _pos(p, "MID position P")
    return s[max(p - 1, 0) : max(p - 1, 0) + n] if p >= 1 else ""


def _insert(s1, s2, p):
    p = _pos(p, "INSERT position P")
    return s1[:p] + s2 + s1[p:]


def _delete(s, n, p):
    n, p = _pos(n, "DELETE length L"), _pos(p, "DELETE position P")
    if p < 1:
        return s
    return s[: p - 1] + s[p - 1 + n :]


def _replace(s1, s2, n, p):
    n, p = _pos(n, "REPLACE length L"), _pos(p, "REPLACE position P")
    p = max(p, 1)
    return s1[: p - 1] + s2 + s1[p - 1 + n :]


def _find(s1, s2):
    return s1.find(s2) + 1 if s2 else 0


def shift(func: str, value: int, n: int, bits: int) -> int:
    """SHL/SHR/ROL/ROR on an unsigned bit string of `bits` width."""
    mask = (1 << bits) - 1
    value &= mask
    n = int(n)
    if n < 0:
        raise FunctionError(f"{func} shift count must not be negative (got {n})")
    if func == "SHL":
        return (value << n) & mask
    if func == "SHR":
        return value >> n
    n %= bits
    if func == "ROL":
        return ((value << n) | (value >> (bits - n))) & mask
    return ((value >> n) | (value << (bits - n))) & mask  # ROR


SHIFT_FUNCTIONS = {"SHL", "SHR", "ROL", "ROR"}
DAY_MS = 86_400_000

FUNCTIONS: dict[str, Callable[..., Any]] = {
    # numeric
    "ABS": abs,
    "SQRT": _math(math.sqrt, "SQRT"),
    "LN": _math(math.log, "LN"),
    "LOG": _math(math.log10, "LOG"),
    "EXP": _math(math.exp, "EXP"),
    "SIN": _math(math.sin, "SIN"),
    "COS": _math(math.cos, "COS"),
    "TAN": _math(math.tan, "TAN"),
    "ASIN": _math(math.asin, "ASIN"),
    "ACOS": _math(math.acos, "ACOS"),
    "ATAN": _math(math.atan, "ATAN"),
    "EXPT": _expt,
    "TRUNC": lambda x: int(x),
    "ADD": lambda *a: sum(a[1:], a[0]),
    "MUL": lambda *a: math.prod(a),
    "SUB": lambda a, b: a - b,
    "DIV": _div,
    "MOD": _mod,
    "MOVE": lambda x: x,
    # selection
    "SEL": lambda g, a, b: b if g else a,
    "MAX": lambda *a: max(a),
    "MIN": lambda *a: min(a),
    "LIMIT": lambda mn, x, mx: max(mn, min(x, mx)),
    "MUX": _mux,
    # comparison (extensible)
    "GT": _chain(lambda x, y: x > y),
    "GE": _chain(lambda x, y: x >= y),
    "EQ": _chain(lambda x, y: x == y),
    "LE": _chain(lambda x, y: x <= y),
    "LT": _chain(lambda x, y: x < y),
    "NE": lambda a, b: a != b,
    # strings
    "LEN": len,
    "LEFT": _left,
    "RIGHT": _right,
    "MID": _mid,
    "CONCAT": lambda *a: "".join(a),
    "INSERT": _insert,
    "DELETE": _delete,
    "REPLACE": _replace,
    "FIND": _find,
    # time and date (all values are milliseconds)
    "ADD_TIME": lambda a, b: a + b,
    "SUB_TIME": lambda a, b: a - b,
    "MULTIME": lambda a, b: a * b,
    "DIVTIME": lambda a, b: _div(a, b),
    "ADD_TOD_TIME": lambda a, b: (a + b) % DAY_MS,
    "ADD_DT_TIME": lambda a, b: a + b,
    "SUB_DATE_DATE": lambda a, b: a - b,
    "SUB_TOD_TIME": lambda a, b: (a - b) % DAY_MS,
    "SUB_TOD_TOD": lambda a, b: a - b,
    "SUB_DT_TIME": lambda a, b: a - b,
    "SUB_DT_DT": lambda a, b: a - b,
    "CONCAT_DATE_TOD": lambda d, t: d + t,
}
# shift functions are dispatched by the interpreter (they need the operand's bit width)
for _f in SHIFT_FUNCTIONS:
    FUNCTIONS[_f] = lambda *a, _n=_f: shift(_n, a[0], a[1], 32)

# Formal parameter names, for calls like LIMIT(MN := 0, IN := x, MX := 10).
# A trailing '*' marks an extensible parameter list (IN1, IN2, IN3, ...).
FUNCTION_PARAMS: dict[str, list[str]] = {
    "SEL": ["G", "IN0", "IN1"],
    "LIMIT": ["MN", "IN", "MX"],
    "MUX": ["K", "IN0*"],
    "EXPT": ["IN1", "IN2"],
    "SUB": ["IN1", "IN2"],
    "DIV": ["IN1", "IN2"],
    "MOD": ["IN1", "IN2"],
    "NE": ["IN1", "IN2"],
    "ADD": ["IN1*"],
    "MUL": ["IN1*"],
    "MAX": ["IN1*"],
    "MIN": ["IN1*"],
    "GT": ["IN1*"],
    "GE": ["IN1*"],
    "EQ": ["IN1*"],
    "LE": ["IN1*"],
    "LT": ["IN1*"],
    "CONCAT": ["IN1*"],
    "SHL": ["IN", "N"],
    "SHR": ["IN", "N"],
    "ROL": ["IN", "N"],
    "ROR": ["IN", "N"],
    "LEFT": ["IN", "L"],
    "RIGHT": ["IN", "L"],
    "MID": ["IN", "L", "P"],
    "INSERT": ["IN1", "IN2", "P"],
    "DELETE": ["IN", "L", "P"],
    "REPLACE": ["IN1", "IN2", "L", "P"],
    "FIND": ["IN1", "IN2"],
    "ADD_TIME": ["IN1", "IN2"],
    "SUB_TIME": ["IN1", "IN2"],
    "MULTIME": ["IN1", "IN2"],
    "DIVTIME": ["IN1", "IN2"],
    "ADD_TOD_TIME": ["IN1", "IN2"],
    "ADD_DT_TIME": ["IN1", "IN2"],
    "SUB_DATE_DATE": ["IN1", "IN2"],
    "SUB_TOD_TIME": ["IN1", "IN2"],
    "SUB_TOD_TOD": ["IN1", "IN2"],
    "SUB_DT_TIME": ["IN1", "IN2"],
    "SUB_DT_DT": ["IN1", "IN2"],
    "CONCAT_DATE_TOD": ["IN1", "IN2"],
}


def order_args(func: str, args: list, named: dict) -> list:
    """Merge positional and named arguments of a standard function call into positional order.

    Raises KeyError(param) for an unknown parameter name."""
    if not named:
        return list(args)
    params = FUNCTION_PARAMS.get(func, ["IN"])
    if params[-1].endswith("*"):
        stem = params[-1][:-1]
        base = stem.rstrip("0123456789")
        first = int(stem[len(base) :] or 0)
        fixed = params[:-1]
        extra = {f"{base}{first + i}": len(fixed) + i for i in range(len(named) + len(args) + 1)}
        index = {p: i for i, p in enumerate(fixed)} | extra
    else:
        index = {p: i for i, p in enumerate(params)}
    out = list(args) + [None] * max(0, max((index[k] for k in named if k in index), default=-1) + 1 - len(args))
    for k, v in named.items():
        if k not in index:
            raise KeyError(k)
        out[index[k]] = v
    return out


# ---------------------------------------------------------------- conversions
_CONV_TYPES = {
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
    "DATE",
    "TOD",
    "DT",
    "STRING",
    "TIME_OF_DAY",
    "DATE_AND_TIME",
}
_ALIAS = {"TIME_OF_DAY": "TOD", "DATE_AND_TIME": "DT"}
_BITS = {"SINT": 8, "INT": 16, "DINT": 32, "LINT": 64, "USINT": 8, "UINT": 16, "UDINT": 32, "ULINT": 64}
_BITS |= {"BYTE": 8, "WORD": 16, "DWORD": 32, "LWORD": 64}
_SIGNED = {"SINT", "INT", "DINT", "LINT"}


def split_conversion(func: str) -> tuple[str, str] | None:
    """'INT_TO_REAL' -> ('INT', 'REAL'); None if `func` is not a known conversion."""
    if "_TO_" not in func:
        return None
    for i in range(len(func)):
        if func.startswith("_TO_", i):
            src, dst = func[:i], func[i + 4 :]
            if src in _CONV_TYPES and dst in _CONV_TYPES and src != dst:
                return _ALIAS.get(src, src), _ALIAS.get(dst, dst)
    return None


def is_conversion(func: str) -> bool:
    return split_conversion(func) is not None


def _wrap(dst: str, v: int) -> int:
    bits = _BITS[dst]
    if dst in _SIGNED:
        half = 1 << (bits - 1)
        return ((v + half) % (1 << bits)) - half
    return v & ((1 << bits) - 1)


def format_time(ms: int) -> str:
    """matiec's TIME_TO_STRING format: T#1d2h3m4s5ms style, largest units first."""
    sign = "-" if ms < 0 else ""
    ms = abs(ms)
    d, rem = divmod(ms, DAY_MS)
    h, rem = divmod(rem, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, frac = divmod(rem, 1000)
    parts = [f"{d}d"]
    if h or m or s or frac:
        parts.append(f"{h}h")
    if m or s or frac:
        parts.append(f"{m}m")
    if s or frac:
        parts.append(f"{s}s")
    if frac:
        parts.append(f"{frac}ms")
    return f"T#{sign}{''.join(parts)}"


def _format_real(v: float) -> str:
    for digits in range(15, 18):
        s = f"{v:.{digits}g}"
        if float(s) == v:
            return s
    return repr(v)  # pragma: no cover


def _parse_int(s: str) -> int:
    t = s.strip().replace("_", "").upper()
    for prefix in ("SINT#", "INT#", "DINT#", "LINT#", "UINT#", "UDINT#", "USINT#", "ULINT#"):
        if t.startswith(prefix):
            t = t[len(prefix) :]
    try:
        if "#" in t:
            base, digits = t.split("#", 1)
            return int(digits, int(base))
        return int(float(t)) if "." in t else int(t)
    except ValueError:
        return 0


def convert(func: str, value):
    """Handle X_TO_Y conversions with matiec's semantics.

    REAL -> integer rounds to nearest with ties to even; integer -> integer wraps;
    TIME <-> number counts *seconds* (matiec/OpenPLC behaviour, unlike CODESYS ms)."""
    parts = split_conversion(func)
    if parts is None:  # tolerate odd names, e.g. from older callers
        _, _, dst = func.partition("_TO_")
        src = ""
    else:
        src, dst = parts
    dst = _ALIAS.get(dst.upper(), dst.upper())
    if src in ("TIME", "DATE", "TOD", "DT") and dst not in ("TIME", "DATE", "TOD", "DT", "STRING"):
        value = value / 1000 if dst in ("REAL", "LREAL") else int(value / 1000)
    if src == "STRING":
        text = str(value)
        if dst == "BOOL":
            return text.strip().upper() in ("TRUE", "1")
        if dst in ("REAL", "LREAL"):
            try:
                return float(text.strip().replace("_", ""))
            except ValueError:
                return float(_parse_int(text))
        if dst == "TIME":
            body = text.strip()
            if "#" in body:
                from .lexer import parse_time_literal

                try:
                    return parse_time_literal(body.split("#", 1)[1])
                except ValueError:
                    return 0
            return _parse_int(body) * 1000
        if dst in _BITS:
            return _wrap(dst, _parse_int(text))
        return value
    if dst == "BOOL":
        return bool(value)
    if dst in ("REAL", "LREAL"):
        return float(value)
    if dst in ("TIME", "DATE", "TOD", "DT"):
        if src in ("TIME", "DATE", "TOD", "DT"):
            if dst == "DATE":
                return int(value) - int(value) % DAY_MS
            if dst == "TOD":
                return int(value) % DAY_MS
            return int(value)
        return _real_to_int(value * 1000) if isinstance(value, float) else int(value) * 1000
    if dst == "STRING":
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        if src == "TIME":
            return format_time(int(value))
        if isinstance(value, float):
            return _format_real(value)
        if src in ("BYTE", "WORD", "DWORD", "LWORD"):
            return f"16#{int(value):x}"
        return str(value)
    if dst in _BITS:
        unsigned = dst.startswith("U") or dst in ("BYTE", "WORD", "DWORD", "LWORD")
        v = _real_to_int(value, unsigned) if isinstance(value, float) else int(value)
        return _wrap(dst, v)
    return _real_to_int(value) if isinstance(value, float) else int(value)  # pragma: no cover
