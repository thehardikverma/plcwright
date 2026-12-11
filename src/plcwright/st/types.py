"""The IEC 61131-3 type model shared by the analyzer and the interpreter,
plus the runtime value classes for derived types (arrays, structs, enums).

Representation of values at runtime:

* BOOL -> bool; integer and bit-string types -> int (wrapped to the type's width
  on every store, like a real PLC); REAL/LREAL -> float; STRING -> str.
* TIME, DATE, TIME_OF_DAY and DATE_AND_TIME -> int milliseconds (DATE/DT since
  1970-01-01, TOD since midnight).
* Enumerations -> EnumValue (a str subclass that knows its type and ordinal).
* ARRAY -> STArray, STRUCT -> STStruct (both deep-copied on assignment).
"""

from __future__ import annotations

from typing import Any

SIGNED_INTS = {"SINT": 8, "INT": 16, "DINT": 32, "LINT": 64}
UNSIGNED_INTS = {"USINT": 8, "UINT": 16, "UDINT": 32, "ULINT": 64}
BIT_STRINGS = {"BYTE": 8, "WORD": 16, "DWORD": 32, "LWORD": 64}
REAL_TYPES = {"REAL", "LREAL"}
DATE_TIME_TYPES = {"TIME", "DATE", "TOD", "DT"}
TYPE_ALIASES = {"TIME_OF_DAY": "TOD", "DATE_AND_TIME": "DT"}

INT_TYPES = set(SIGNED_INTS) | set(UNSIGNED_INTS) | set(BIT_STRINGS)  # historical name: every integer-valued type
ANY_INT = set(SIGNED_INTS) | set(UNSIGNED_INTS)
ELEMENTARY_TYPES = {"BOOL", "STRING", "WSTRING", *INT_TYPES, *REAL_TYPES, *DATE_TIME_TYPES, "LTIME"}

DEFAULT_STRING_LENGTH = 126  # matiec's STR_MAX_LEN, i.e. what OpenPLC really stores


class TypeErrorST(Exception):
    """Raised while resolving declarations (unknown types, bad bounds...)."""

    def __init__(self, msg: str, line: int = 0, col: int = 0):
        super().__init__(msg)
        self.msg, self.line, self.col = msg, line, col


class STValueError(Exception):
    """Raised by `Type.coerce` when a value does not fit (subrange, enum)."""


# ------------------------------------------------------------------ types
class Type:
    """Base class. `name` is the display name; `init` an optional default-value expression."""

    name: str = "?"
    init: Any = None

    @property
    def category(self) -> str:  # BOOL INT BIT REAL TIME DATE TOD DT STRING ENUM ARRAY STRUCT FB
        raise NotImplementedError

    def default(self, eval_init) -> Any:
        raise NotImplementedError

    def coerce(self, v):
        return v

    def __repr__(self) -> str:
        return self.name


class Elem(Type):
    def __init__(self, name: str, init=None):
        self.name = name
        self.init = init
        n = name
        if n in SIGNED_INTS:
            bits = SIGNED_INTS[n]
            half, full = 1 << (bits - 1), 1 << bits
            self.coerce = lambda v: ((int(v) + half) % full) - half  # type: ignore[method-assign]
            self._cat = "INT"
        elif n in UNSIGNED_INTS or n in BIT_STRINGS:
            mask = (1 << (UNSIGNED_INTS.get(n) or BIT_STRINGS[n])) - 1
            self.coerce = lambda v: int(v) & mask  # type: ignore[method-assign]
            self._cat = "INT" if n in UNSIGNED_INTS else "BIT"
        elif n == "BOOL":
            self.coerce = bool  # type: ignore[method-assign]
            self._cat = "BOOL"
        elif n in REAL_TYPES:
            self.coerce = float  # type: ignore[method-assign]
            self._cat = "REAL"
        elif n in DATE_TIME_TYPES or n == "LTIME":
            self.coerce = lambda v: round(v) if isinstance(v, float) else int(v)  # type: ignore[method-assign]
            self._cat = "TIME" if n in ("TIME", "LTIME") else n
        else:  # pragma: no cover - guarded by resolve()
            raise TypeErrorST(f"unknown elementary type {name}")

    @property
    def bits(self) -> int:
        return SIGNED_INTS.get(self.name) or UNSIGNED_INTS.get(self.name) or BIT_STRINGS.get(self.name) or 1

    @property
    def category(self) -> str:
        return self._cat

    def default(self, eval_init):
        if self.init is not None:
            return self.coerce(eval_init(self.init))
        if self._cat == "BOOL":
            return False
        if self._cat == "REAL":
            return 0.0
        return 0

    def with_init(self, name: str, init) -> Elem:
        t = Elem(self.name, init)
        t.alias = name  # type: ignore[attr-defined]
        return t


class StringT(Type):
    def __init__(self, length: int | None = None, init=None, wide: bool = False):
        self.length = length or DEFAULT_STRING_LENGTH
        self.declared_length = length
        self.wide = wide
        self.name = ("WSTRING" if wide else "STRING") + (f"[{length}]" if length else "")
        self.init = init

    @property
    def category(self) -> str:
        return "STRING"

    def coerce(self, v):
        s = v if isinstance(v, str) else str(v)
        return s[: self.length]

    def default(self, eval_init):
        return self.coerce(eval_init(self.init)) if self.init is not None else ""


class SubrangeT(Type):
    def __init__(self, name: str, base: Elem, lo: int, hi: int, init=None):
        self.name, self.base, self.lo, self.hi, self.init = name, base, lo, hi, init

    @property
    def category(self) -> str:
        return self.base.category

    @property
    def bits(self) -> int:
        return self.base.bits

    def coerce(self, v):
        v = self.base.coerce(v)
        if not (self.lo <= v <= self.hi):
            raise STValueError(f"value {v} is outside the subrange {self.lo}..{self.hi} of {self.name}")
        return v

    def default(self, eval_init):
        if self.init is not None:
            return self.coerce(eval_init(self.init))
        return self.lo if not (self.lo <= 0 <= self.hi) else 0


class EnumValue(str):
    """An enumeration value. Compares equal by name; orders by declaration position."""

    enum: EnumT
    ordinal: int

    def __new__(cls, enum: EnumT, name: str) -> EnumValue:
        obj = super().__new__(cls, name)
        obj.enum = enum
        obj.ordinal = enum.values.index(name)
        return obj

    def __repr__(self) -> str:
        return f"{self.enum.name}#{self!s}"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, EnumValue):
            return self.enum is other.enum and str.__eq__(self, other)
        return str.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)

    __hash__ = str.__hash__

    def _ord(self, other) -> int:
        if not isinstance(other, EnumValue):
            return NotImplemented
        return other.ordinal

    def __lt__(self, other):
        return self.ordinal < self._ord(other)

    def __le__(self, other):
        return self.ordinal <= self._ord(other)

    def __gt__(self, other):
        return self.ordinal > self._ord(other)

    def __ge__(self, other):
        return self.ordinal >= self._ord(other)


class EnumT(Type):
    def __init__(self, name: str, values: list[str], init=None, displays: list[str] | None = None):
        self.name, self.values, self.init = name, list(values), init
        self.displays = displays or list(values)
        self.members = {v: EnumValue(self, v) for v in self.values}

    @property
    def category(self) -> str:
        return "ENUM"

    def coerce(self, v):
        if isinstance(v, EnumValue) and v.enum is self:
            return v
        if isinstance(v, str) and v.upper() in self.members:
            return self.members[v.upper()]
        raise STValueError(f"{v!r} is not a value of {self.name} ({', '.join(self.values)})")

    def default(self, eval_init):
        if self.init is not None:
            return self.coerce(eval_init(self.init))
        return self.members[self.values[0]]


class ArrayT(Type):
    def __init__(self, dims: list[tuple[int, int]], elem: Type, init=None, name: str = ""):
        self.dims, self.elem, self.init = list(dims), elem, init
        self.name = name or "ARRAY[" + ", ".join(f"{a}..{b}" for a, b in dims) + f"] OF {elem.name}"
        self.size = 1
        for lo, hi in dims:
            self.size *= hi - lo + 1

    @property
    def category(self) -> str:
        return "ARRAY"

    def coerce(self, v):
        if not isinstance(v, STArray) or v.type.dims != self.dims:
            raise STValueError(f"cannot store {v!r} in {self.name}")
        return v.copy()

    def default(self, eval_init):
        arr = STArray(self, [self.elem.default(eval_init) for _ in range(self.size)])
        if self.init is not None:
            arr = apply_init(self, arr, eval_init(self.init))
        return arr


class StructT(Type):
    def __init__(self, name: str, fields: dict[str, Type], inits: dict[str, Any] | None = None, init=None):
        self.name, self.fields, self.inits, self.init = name, fields, inits or {}, init
        self.displays: dict[str, str] = {}

    @property
    def category(self) -> str:
        return "STRUCT"

    def coerce(self, v):
        if not isinstance(v, STStruct) or v.type is not self:
            raise STValueError(f"cannot store {v!r} in {self.name}")
        return v.copy()

    def default(self, eval_init):
        vals = {}
        for f, t in self.fields.items():
            vals[f] = t.default(eval_init)
            if f in self.inits:
                vals[f] = apply_init(t, vals[f], eval_init(self.inits[f]))
        s = STStruct(self, vals)
        if self.init is not None:
            s = apply_init(self, s, eval_init(self.init))
        return s


class FBT(Type):
    """A function block type: a standard one (`std` is its class) or a user POU."""

    def __init__(self, name: str, std=None, pou=None):
        self.name, self.std, self.pou = name, std, pou

    @property
    def category(self) -> str:
        return "FB"

    def default(self, eval_init):  # instances are created by the interpreter
        raise NotImplementedError


# ------------------------------------------------------------ runtime values
class STArray:
    __slots__ = ("data", "type")

    def __init__(self, type_: ArrayT, data: list):
        self.type, self.data = type_, data

    def offset(self, idx: list[int]) -> int:
        dims = self.type.dims
        if len(idx) != len(dims):
            raise IndexError(f"{self.type.name} needs {len(dims)} index(es), got {len(idx)}")
        off = 0
        for i, (lo, hi) in zip(idx, dims):
            if not (lo <= i <= hi):
                raise IndexError(f"index {i} is outside the bounds {lo}..{hi}")
            off = off * (hi - lo + 1) + (i - lo)
        return off

    def get(self, idx: list[int]):
        return self.data[self.offset(idx)]

    def copy(self) -> STArray:
        return STArray(self.type, [_copy(v) for v in self.data])

    def fill(self, values: list):
        """Initialise from a flat value list (already expanded `[3(0), 1]`)."""
        if len(values) > len(self.data):
            raise STValueError(f"{len(values)} initial values for {self.type.name} with {len(self.data)} elements")
        for i, v in enumerate(values):
            self.data[i] = apply_init(self.type.elem, self.data[i], v)

    def to_list(self):
        """Nested Python lists (one level per dimension)."""
        sizes = [hi - lo + 1 for lo, hi in self.type.dims]

        def build(start: int, d: int):
            if d == len(sizes) - 1:
                return [to_python(v) for v in self.data[start : start + sizes[d]]]
            step = 1
            for s in sizes[d + 1 :]:
                step *= s
            return [build(start + k * step, d + 1) for k in range(sizes[d])]

        return build(0, 0)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, STArray) and self.data == other.data

    def __repr__(self) -> str:
        return repr(self.to_list())


class STStruct:
    __slots__ = ("type", "values")

    def __init__(self, type_: StructT, values: dict):
        self.type, self.values = type_, values

    def copy(self) -> STStruct:
        return STStruct(self.type, {k: _copy(v) for k, v in self.values.items()})

    def update(self, values: dict):
        for k, v in values.items():
            if k not in self.type.fields:
                raise STValueError(f"{self.type.name} has no field {k}")
            self.values[k] = apply_init(self.type.fields[k], self.values[k], v)

    def to_dict(self) -> dict:
        return {k: to_python(v) for k, v in self.values.items()}

    def __eq__(self, other: object) -> bool:
        return isinstance(other, STStruct) and self.type is other.type and self.values == other.values

    def __repr__(self) -> str:
        return f"{self.type.name}({', '.join(f'{k}={v!r}' for k, v in self.values.items())})"


def apply_init(t: Type, current, v):
    """Apply an evaluated initialiser: a list for arrays, a dict for structs, else a scalar."""
    if isinstance(t, ArrayT) and isinstance(v, list):
        arr = current.copy()
        arr.fill(v)
        return arr
    if isinstance(t, StructT) and isinstance(v, dict):
        st = current.copy()
        st.update(v)
        return st
    return t.coerce(v)


def _copy(v):
    return v.copy() if isinstance(v, (STArray, STStruct)) else v


def to_python(v):
    """Plain JSON-friendly Python data for any runtime value."""
    if isinstance(v, STArray):
        return v.to_list()
    if isinstance(v, STStruct):
        return v.to_dict()
    if isinstance(v, EnumValue):
        return str(v)
    return v


def category_of(type_name: str) -> str:
    """Category of an elementary type name ('INT' for DINT, 'BIT' for WORD...)."""
    n = TYPE_ALIASES.get(type_name, type_name)
    if n == "BOOL":
        return "BOOL"
    if n in ANY_INT:
        return "INT"
    if n in BIT_STRINGS:
        return "BIT"
    if n in REAL_TYPES:
        return "REAL"
    if n in ("TIME", "LTIME"):
        return "TIME"
    if n in DATE_TIME_TYPES:
        return n
    if n in ("STRING", "WSTRING"):
        return "STRING"
    return "ANY"
