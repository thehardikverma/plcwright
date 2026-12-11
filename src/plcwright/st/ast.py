"""AST node classes for the Structured Text subset."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------- expressions
@dataclass
class Expr:
    line: int


@dataclass
class Literal(Expr):
    value: Any
    type: str  # BOOL, INT, REAL, TIME, STRING


@dataclass
class Name(Expr):
    name: str


@dataclass
class Member(Expr):
    base: str  # FB instance name, e.g. T1
    member: str  # e.g. Q, ET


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


# ----------------------------------------------------------------- statements
@dataclass
class Stmt:
    line: int


@dataclass
class Target:
    name: str
    member: str | None = None

    @property
    def key(self) -> str:
        return self.name if self.member is None else f"{self.name}.{self.member}"


@dataclass
class Assign(Stmt):
    target: Target
    value: Expr


@dataclass
class FBCall(Stmt):
    instance: str
    inputs: dict  # param -> Expr
    outputs: dict  # param -> Target  (Q => var)


@dataclass
class If(Stmt):
    branches: list  # list[(cond Expr, body list[Stmt])]
    else_body: list | None = None


@dataclass
class CaseBranch:
    labels: list  # list[(lo, hi)] ints
    body: list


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
class Return(Stmt):
    pass


# ------------------------------------------------------------------ program
@dataclass
class VarDecl:
    name: str
    section: str  # VAR_INPUT, VAR_OUTPUT, VAR, VAR_IN_OUT ...
    type_name: str
    init: Expr | None
    line: int
    at: str | None = None
    constant: bool = False
    display: str = ""  # name as written in the source (ST is case-insensitive)


@dataclass
class Program:
    name: str
    decls: list  # list[VarDecl]
    body: list  # list[Stmt]
    line: int
    end_line: int = 0

    def decl(self, name: str) -> VarDecl | None:
        name = name.upper()
        for d in self.decls:
            if d.name == name:
                return d
        return None

    def section(self, section: str) -> list:
        return [d for d in self.decls if d.section == section]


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


def stmt_exprs(s):
    """Expressions directly owned by a statement (not nested statements)."""
    if isinstance(s, Assign):
        return [s.value]
    if isinstance(s, FBCall):
        return list(s.inputs.values())
    if isinstance(s, If):
        return [c for c, _ in s.branches]
    if isinstance(s, Case):
        return [s.selector]
    if isinstance(s, For):
        return [x for x in (s.start, s.end, s.step) if x is not None]
    if isinstance(s, (While, Repeat)):
        return [s.cond]
    return []
