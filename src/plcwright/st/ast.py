"""AST node classes for IEC 61131-3 Structured Text.

Every node records the 1-based `line` (and, where known, `col`) where it starts
so diagnostics can point at the exact spot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------- expressions
@dataclass
class Expr:
    line: int
    col: int = field(default=0, kw_only=True, compare=False)


@dataclass
class Literal(Expr):
    value: Any
    type: str  # BOOL, INT, REAL, TIME, DATE, TOD, DT, STRING, WSTRING
    typed: str | None = None  # explicit IEC type prefix (INT#5 -> 'INT'), else None


@dataclass
class EnumLiteral(Expr):
    """A qualified enumeration value, e.g. `Mode#RUNNING`."""

    type_name: str
    value: str


@dataclass
class Name(Expr):
    name: str


@dataclass
class Member(Expr):
    """`base.member` where base is a plain variable name (FB instance or STRUCT)."""

    base: str
    member: str


@dataclass
class FieldAccess(Expr):
    """`<expr>.member` for chains that start with something other than a plain name
    (e.g. `recipes[i].speed`, `cell.axis.pos`)."""

    obj: Expr
    member: str


@dataclass
class Index(Expr):
    """`<expr>[i, j]` array element access."""

    obj: Expr
    indices: list  # list[Expr]


@dataclass
class Unary(Expr):
    op: str  # NOT, -
    operand: Expr


@dataclass
class Binary(Expr):
    op: str  # OR XOR AND = <> < > <= >= + - * / MOD **
    left: Expr
    right: Expr


@dataclass
class Call(Expr):
    func: str
    args: list  # list[Expr] (positional)
    named: dict = field(default_factory=dict)  # name -> Expr
    outputs: dict = field(default_factory=dict)  # VAR_OUTPUT name -> Target  (F(a := 1, b => x))


def root_name(e: Expr) -> str | None:
    """The variable a (possibly nested) access starts from: `a[i].b.c` -> 'A'."""
    while True:
        if isinstance(e, Name):
            return e.name
        if isinstance(e, Member):
            return e.base
        if isinstance(e, (FieldAccess, Index)):
            e = e.obj
        else:
            return None


# ----------------------------------------------------------------- statements
@dataclass
class Stmt:
    line: int
    col: int = field(default=0, kw_only=True, compare=False)


@dataclass
class Target:
    """Left-hand side of an assignment or an `=>` output binding.

    `name` is always the root variable. `member` is set for the simple
    `name.member` form. `access` holds the full access expression for anything
    more complex (array elements, nested fields) and is None otherwise."""

    name: str
    member: str | None = None
    access: Expr | None = None

    @property
    def key(self) -> str:
        if self.access is not None:
            return format_expr(self.access)
        return self.name if self.member is None else f"{self.name}.{self.member}"

    @property
    def whole(self) -> bool:
        """True when the target is the whole root variable (`x := ...`)."""
        return self.member is None and self.access is None

    def as_expr(self, line: int = 0) -> Expr:
        if self.access is not None:
            return self.access
        if self.member is not None:
            return Member(line, self.name, self.member)
        return Name(line, self.name)


@dataclass
class Assign(Stmt):
    target: Target
    value: Expr


@dataclass
class FBCall(Stmt):
    instance: str
    inputs: dict  # param -> Expr
    outputs: dict  # param -> Target  (Q => var)
    positional: list = field(default_factory=list)  # non-formal call: T1(TRUE, T#1s)


@dataclass
class If(Stmt):
    branches: list  # list[(cond Expr, body list[Stmt])]
    else_body: list | None = None


@dataclass
class CaseBranch:
    labels: list  # list[(lo, hi)]: ints, or enum value names (str, possibly 'TYPE#VALUE')
    body: list
    line: int = 0


@dataclass
class Case(Stmt):
    selector: Expr
    branches: list  # list[CaseBranch]
    else_body: list | None = None


@dataclass
class For(Stmt):
    var: str
    start: Expr
    end: Expr
    step: Expr | None
    body: list


@dataclass
class While(Stmt):
    cond: Expr
    body: list


@dataclass
class Repeat(Stmt):
    body: list
    cond: Expr


@dataclass
class Exit(Stmt):
    pass


@dataclass
class Continue(Stmt):
    pass


@dataclass
class Return(Stmt):
    pass


# --------------------------------------------------------------- type specs
@dataclass
class TypeSpec:
    line: int
    col: int = field(default=0, kw_only=True, compare=False)


@dataclass
class NamedType(TypeSpec):
    name: str  # elementary, standard FB, or a user TYPE / FUNCTION_BLOCK name


@dataclass
class StringType(TypeSpec):
    length: int | None = None
    wide: bool = False


@dataclass
class ArraySpec(TypeSpec):
    dims: list  # list[(lo Expr, hi Expr)]
    elem: TypeSpec


@dataclass
class StructSpec(TypeSpec):
    fields: list  # list[VarDecl]  (section 'STRUCT')


@dataclass
class EnumSpec(TypeSpec):
    values: list  # list[str]
    displays: list = field(default_factory=list)


@dataclass
class SubrangeSpec(TypeSpec):
    base: str
    lo: Expr
    hi: Expr


@dataclass
class TypeDecl:
    """One entry of a TYPE ... END_TYPE block."""

    name: str
    spec: TypeSpec
    init: Expr | None
    line: int
    display: str = ""


# ------------------------------------------------------------------ POUs
@dataclass
class VarDecl:
    name: str
    section: str  # VAR_INPUT, VAR_OUTPUT, VAR, VAR_IN_OUT, VAR_TEMP, VAR_GLOBAL, VAR_EXTERNAL, STRUCT
    type_name: str  # 'BOOL', 'TON', a user type name, or 'ARRAY' / 'STRUCT' / 'ENUM' / 'SUBRANGE' / 'STRING'
    init: Expr | None
    line: int
    at: str | None = None
    constant: bool = False
    display: str = ""  # name as written in the source (ST is case-insensitive)
    retain: bool = False
    spec: TypeSpec | None = None
    col: int = 0


@dataclass
class POU:
    """A program organisation unit: PROGRAM, FUNCTION_BLOCK or FUNCTION."""

    name: str
    decls: list  # list[VarDecl]
    body: list  # list[Stmt]
    line: int
    end_line: int = 0
    kind: str = "PROGRAM"  # PROGRAM | FUNCTION_BLOCK | FUNCTION
    return_spec: TypeSpec | None = None  # FUNCTION result type
    display: str = ""

    def decl(self, name: str) -> VarDecl | None:
        name = name.upper()
        for d in self.decls:
            if d.name == name:
                return d
        return None

    def section(self, section: str) -> list:
        return [d for d in self.decls if d.section == section]


@dataclass
class Program(POU):
    """The PROGRAM plus everything else the source file declares."""

    types: dict = field(default_factory=dict)  # NAME -> TypeDecl
    functions: dict = field(default_factory=dict)  # NAME -> POU (kind FUNCTION)
    function_blocks: dict = field(default_factory=dict)  # NAME -> POU (kind FUNCTION_BLOCK)
    compat_notes: list = field(default_factory=list)  # (line, col, msg): simulated, but matiec rejects it

    def pous(self) -> list[POU]:
        """Every POU in the file: user FUNCTIONs, FUNCTION_BLOCKs, then the PROGRAM."""
        return [*self.functions.values(), *self.function_blocks.values(), self]


# ------------------------------------------------------------------ walkers
def walk_stmts(stmts, depth=0, parents=()):
    """Yield (stmt, depth, parents) for every statement, recursively.

    `parents` is a tuple of (container_stmt, branch_index) for each enclosing
    IF/CASE/loop; branch_index identifies which branch the statement lives in
    (-1 for ELSE, the loop body is index 0)."""
    for s in stmts:
        yield s, depth, parents
        if isinstance(s, If):
            for i, (_, body) in enumerate(s.branches):
                yield from walk_stmts(body, depth + 1, parents + ((s, i),))
            if s.else_body:
                yield from walk_stmts(s.else_body, depth + 1, parents + ((s, -1),))
        elif isinstance(s, Case):
            for i, b in enumerate(s.branches):
                yield from walk_stmts(b.body, depth + 1, parents + ((s, i),))
            if s.else_body:
                yield from walk_stmts(s.else_body, depth + 1, parents + ((s, -1),))
        elif isinstance(s, (For, While, Repeat)):
            yield from walk_stmts(s.body, depth + 1, parents + ((s, 0),))


def walk_expr(e):
    """Yield every sub-expression of e (including e)."""
    if e is None:
        return
    yield e
    if isinstance(e, Unary):
        yield from walk_expr(e.operand)
    elif isinstance(e, Binary):
        yield from walk_expr(e.left)
        yield from walk_expr(e.right)
    elif isinstance(e, Call):
        for a in e.args:
            yield from walk_expr(a)
        for a in e.named.values():
            yield from walk_expr(a)
    elif isinstance(e, Index):
        yield from walk_expr(e.obj)
        for a in e.indices:
            yield from walk_expr(a)
    elif isinstance(e, FieldAccess):
        yield from walk_expr(e.obj)


def target_index_exprs(t: Target) -> list:
    """Expressions *read* while evaluating a target (array subscripts)."""
    if t.access is None:
        return []
    return [i for x in walk_expr(t.access) if isinstance(x, Index) for i in x.indices]


def stmt_exprs(s):
    """Expressions directly owned by a statement (not nested statements)."""
    if isinstance(s, Assign):
        return [s.value, *target_index_exprs(s.target)]
    if isinstance(s, FBCall):
        return [*s.inputs.values(), *s.positional]
    if isinstance(s, If):
        return [c for c, _ in s.branches]
    if isinstance(s, Case):
        return [s.selector]
    if isinstance(s, For):
        return [x for x in (s.start, s.end, s.step) if x is not None]
    if isinstance(s, (While, Repeat)):
        return [s.cond]
    return []


def written_targets(s) -> list[Target]:
    """Targets a statement writes to directly (assignment LHS, `=>` bindings, FOR variable)."""
    if isinstance(s, Assign):
        return [s.target]
    if isinstance(s, FBCall):
        return list(s.outputs.values())
    if isinstance(s, For):
        return [Target(s.var)]
    return []


# ------------------------------------------------------------------ printing
_PREC = {"OR": 1, "XOR": 2, "AND": 3, "=": 4, "<>": 4, "<": 5, ">": 5, "<=": 5, ">=": 5}
_PREC.update({"+": 6, "-": 6, "*": 7, "/": 7, "MOD": 7, "**": 8})


def format_expr(e: Expr, parent_prec: int = 0) -> str:
    """Render an expression back to ST source (used in diagnostics)."""
    if isinstance(e, Literal):
        if e.type == "BOOL":
            return "TRUE" if e.value else "FALSE"
        if e.type == "STRING":
            return "'" + str(e.value).replace("$", "$$").replace("'", "$'") + "'"
        if e.type == "TIME":
            return f"T#{e.value}ms"
        return str(e.value)
    if isinstance(e, EnumLiteral):
        return f"{e.type_name}#{e.value}"
    if isinstance(e, Name):
        return e.name
    if isinstance(e, Member):
        return f"{e.base}.{e.member}"
    if isinstance(e, FieldAccess):
        return f"{format_expr(e.obj, 99)}.{e.member}"
    if isinstance(e, Index):
        return f"{format_expr(e.obj, 99)}[{', '.join(format_expr(i) for i in e.indices)}]"
    if isinstance(e, Unary):
        inner = format_expr(e.operand, 9)
        return f"NOT {inner}" if e.op == "NOT" else f"-{inner}"
    if isinstance(e, Binary):
        p = _PREC.get(e.op, 0)
        s = f"{format_expr(e.left, p)} {e.op} {format_expr(e.right, p + 1)}"
        return f"({s})" if p < parent_prec else s
    if isinstance(e, Call):
        parts = [format_expr(a) for a in e.args] + [f"{k} := {format_expr(v)}" for k, v in e.named.items()]
        return f"{e.func}({', '.join(parts)})"
    return "?"


# ------------------------------------------------------------ initialisers
@dataclass
class ArrayInit(Expr):
    """`[1, 2, 3(0)]` - items are (repeat count or None, value Expr)."""

    items: list


@dataclass
class StructInit(Expr):
    """`(speed := 10, dwell := T#2s)`."""

    fields: dict  # NAME -> Expr
