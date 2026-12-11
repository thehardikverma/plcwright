"""Recursive-descent parser: tokens -> ast.Program."""

from __future__ import annotations

from . import ast as A
from .lexer import STLexError, Token, tokenize

FB_TYPES = {"TON", "TOF", "TP", "R_TRIG", "F_TRIG", "CTU", "CTD", "CTUD", "SR", "RS"}
ELEMENTARY_TYPES = {
    "BOOL",
    "INT",
    "DINT",
    "SINT",
    "LINT",
    "UINT",
    "UDINT",
    "USINT",
    "ULINT",
    "REAL",
    "LREAL",
    "TIME",
    "BYTE",
    "WORD",
    "DWORD",
    "LWORD",
    "STRING",
}
INT_TYPES = {"INT", "DINT", "SINT", "LINT", "UINT", "UDINT", "USINT", "ULINT", "BYTE", "WORD", "DWORD", "LWORD"}
VAR_SECTIONS = {"VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "VAR_GLOBAL", "VAR_EXTERNAL", "VAR_TEMP"}


_BLOCK_ENDS = {
    "END_PROGRAM",
    "END_IF",
    "END_CASE",
    "END_FOR",
    "END_WHILE",
    "END_REPEAT",
    "UNTIL",
    "ELSIF",
    "ELSE",
    "END_VAR",
}


class STSyntaxError(Exception):
    def __init__(self, msg: str, line: int, col: int = 0):
        super().__init__(f"line {line}: {msg}")
        self.msg, self.line, self.col = msg, line, col


class Parser:
    def __init__(self, tokens: list[Token]):
        self.toks = tokens
        self.i = 0

    # -- helpers ------------------------------------------------------------
    @property
    def tok(self) -> Token:
        return self.toks[self.i]

    def peek(self, k=1) -> Token:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def at(self, kind, value=None) -> bool:
        t = self.tok
        return t.kind == kind and (value is None or t.value == value)

    def at_kw(self, *kws) -> bool:
        return self.tok.kind == "KW" and self.tok.value in kws

    def at_op(self, *ops) -> bool:
        return self.tok.kind == "OP" and self.tok.value in ops

    def advance(self) -> Token:
        t = self.tok
        self.i += 1
        return t

    def error(self, msg, tok=None):
        tok = tok or self.tok
        found = "end of file" if tok.kind == "EOF" else repr(tok.text or tok.value)
        raise STSyntaxError(f"{msg} (found {found})", tok.line, tok.col)

    def expect_kw(self, kw) -> Token:
        if not self.at_kw(kw):
            self.error(f"expected {kw}")
        return self.advance()

    def expect_op(self, op) -> Token:
        if not self.at_op(op):
            self.error(f"expected '{op}'")
        return self.advance()

    def expect_ident(self) -> Token:
        if self.tok.kind != "IDENT":
            self.error("expected a name")
        return self.advance()

    # -- program ------------------------------------------------------------
    def parse_file(self) -> A.Program:
        prog = None
        while not self.at("EOF"):
            if self.at_kw("PROGRAM"):
                if prog is not None:
                    self.error("only one PROGRAM per file is supported")
                prog = self.parse_program()
            elif self.at_kw("CONFIGURATION"):
                self.skip_until_kw("END_CONFIGURATION")
            elif self.at_kw("FUNCTION_BLOCK", "FUNCTION", "TYPE"):
                self.error(
                    "user-defined FUNCTION/FUNCTION_BLOCK/TYPE are not supported "
                    "by this prototype's simulator; put all logic in one PROGRAM"
                )
            else:
                self.error("expected PROGRAM")
        if prog is None:
            raise STSyntaxError("no PROGRAM found", 1)
        return prog

    def skip_until_kw(self, kw):
        while not self.at("EOF") and not self.at_kw(kw):
            self.advance()
        self.expect_kw(kw)

    def parse_program(self) -> A.Program:
        start = self.expect_kw("PROGRAM")
        name = self.expect_ident().value
        decls = []
        while self.at_kw(*VAR_SECTIONS):
            decls.extend(self.parse_var_block())
        body = self.parse_stmts({"END_PROGRAM"})
        end = self.expect_kw("END_PROGRAM")
        return A.Program(name, decls, body, start.line, end.line)

    def parse_var_block(self):
        section = self.advance().value
        constant = False
        while self.at_kw("CONSTANT", "RETAIN", "NON_RETAIN"):
            constant = constant or self.tok.value == "CONSTANT"
            self.advance()
        decls = []
        while not self.at_kw("END_VAR"):
            if self.at("EOF"):
                self.error("missing END_VAR")
            names = [self.expect_ident()]
            while self.at_op(","):
                self.advance()
                names.append(self.expect_ident())
            at = None
            if self.at_kw("AT"):
                self.advance()
                if self.tok.kind != "DIRECT":
                    self.error("expected a located address like %IX0.0")
                at = self.advance().value
            self.expect_op(":")
            if self.at_kw("ARRAY", "STRUCT"):
                self.error("ARRAY/STRUCT types are not supported by this prototype")
            ttok = self.expect_ident()
            tname = ttok.value
            if tname not in ELEMENTARY_TYPES and tname not in FB_TYPES:
                raise STSyntaxError(f"unknown or unsupported type {ttok.text}", ttok.line, ttok.col)
            if tname == "STRING" and self.at_op("["):
                self.advance()
                self.advance()
                self.expect_op("]")
            init = None
            if self.at_op(":="):
                self.advance()
                init = self.parse_expr()
            self.expect_op(";")
            for n in names:
                decls.append(A.VarDecl(n.value, section, tname, init, n.line, at, constant, n.text))
        self.expect_kw("END_VAR")
        return decls

    # -- statements ---------------------------------------------------------
    def parse_stmts(self, terminators: set) -> list:
        stmts = []
        while not (self.tok.kind == "KW" and self.tok.value in terminators):
            if self.at("EOF"):
                self.error("unexpected end of file, expected " + "/".join(sorted(terminators)))
            if self.tok.kind == "KW" and self.tok.value in _BLOCK_ENDS:
                self.error(f"missing {' / '.join(sorted(terminators))} before {self.tok.value}")
            s = self.parse_stmt()
            if s is not None:
                stmts.append(s)
        return stmts

    def parse_stmt(self):
        t = self.tok
        if self.at_op(";"):
            self.advance()
            return None
        if t.kind == "KW":
            kw = t.value
            if kw == "IF":
                return self.parse_if()
            if kw == "CASE":
                return self.parse_case()
            if kw == "FOR":
                return self.parse_for()
            if kw == "WHILE":
                self.advance()
                cond = self.parse_expr()
                self.expect_kw("DO")
                body = self.parse_stmts({"END_WHILE"})
                self.expect_kw("END_WHILE")
                self.semi()
                return A.While(t.line, cond, body)
            if kw == "REPEAT":
                self.advance()
                body = self.parse_stmts({"UNTIL"})
                self.expect_kw("UNTIL")
                cond = self.parse_expr()
                self.expect_kw("END_REPEAT")
                self.semi()
                return A.Repeat(t.line, body, cond)
            if kw == "EXIT":
                self.advance()
                self.semi()
                return A.Exit(t.line)
            if kw == "RETURN":
                self.advance()
                self.semi()
                return A.Return(t.line)
            self.error(f"unexpected keyword {kw}")
        if t.kind != "IDENT":
            self.error("expected a statement")
        name = self.advance().value
        if self.at_op("("):
            return self.parse_fb_call(name, t.line)
        target = A.Target(name)
        if self.at_op("."):
            self.advance()
            target.member = self.expect_ident().value
        if self.at_op("="):
            self.error("use ':=' for assignment, not '='")
        self.expect_op(":=")
        value = self.parse_expr()
        self.expect_op(";")
        return A.Assign(t.line, target, value)

    def semi(self):
        if not self.at_op(";"):
            self.error("expected ';'")
        self.advance()

    def parse_fb_call(self, name, line):
        self.expect_op("(")
        inputs, outputs = {}, {}
        if not self.at_op(")"):
            while True:
                if self.tok.kind != "IDENT" or not (self.peek().kind == "OP" and self.peek().value in (":=", "=>")):
                    self.error("function block calls need named parameters, e.g. T1(IN := x, PT := T#2s)")
                pname = self.advance().value
                op = self.advance().value
                if op == ":=":
                    inputs[pname] = self.parse_expr()
                else:
                    tt = self.expect_ident()
                    tgt = A.Target(tt.value)
                    if self.at_op("."):
                        self.advance()
                        tgt.member = self.expect_ident().value
                    outputs[pname] = tgt
                if self.at_op(","):
                    self.advance()
                    continue
                break
        self.expect_op(")")
        self.expect_op(";")
        return A.FBCall(line, name, inputs, outputs)

    def parse_if(self):
        t = self.expect_kw("IF")
        branches = []
        cond = self.parse_expr()
        self.expect_kw("THEN")
        body = self.parse_stmts({"ELSIF", "ELSE", "END_IF"})
        branches.append((cond, body))
        else_body = None
        while self.at_kw("ELSIF"):
            self.advance()
            c = self.parse_expr()
            self.expect_kw("THEN")
            b = self.parse_stmts({"ELSIF", "ELSE", "END_IF"})
            branches.append((c, b))
        if self.at_kw("ELSE"):
            self.advance()
            else_body = self.parse_stmts({"END_IF"})
        self.expect_kw("END_IF")
        self.semi()
        return A.If(t.line, branches, else_body)

    def parse_case_label_value(self):
        neg = False
        if self.at_op("-"):
            self.advance()
            neg = True
        if self.tok.kind == "INT":
            v = self.advance().value
            return -v if neg else v
        if self.tok.kind == "IDENT":  # named constant (resolved at runtime is hard) -> unsupported
            self.error("CASE labels must be integer literals in this prototype")
        self.error("expected an integer CASE label")

    def parse_case(self):
        t = self.expect_kw("CASE")
        sel = self.parse_expr()
        self.expect_kw("OF")
        branches, else_body = [], None
        while not self.at_kw("END_CASE", "ELSE"):
            labels = []
            while True:
                lo = self.parse_case_label_value()
                hi = lo
                if self.at_op(".."):
                    self.advance()
                    hi = self.parse_case_label_value()
                labels.append((lo, hi))
                if self.at_op(","):
                    self.advance()
                    continue
                break
            self.expect_op(":")
            body = self.parse_case_body()
            branches.append(A.CaseBranch(labels, body))
        if self.at_kw("ELSE"):
            self.advance()
            else_body = self.parse_stmts({"END_CASE"})
        self.expect_kw("END_CASE")
        self.semi()
        return A.Case(t.line, sel, branches, else_body)

    def parse_case_body(self):
        """Statements until the next 'label:' / ELSE / END_CASE."""
        stmts = []
        while True:
            if self.at_kw("END_CASE", "ELSE"):
                break
            if self.at("EOF"):
                self.error("missing END_CASE")
            # Detect next label: INT [.. INT] {, ...} ':'   or  '-' INT
            j = self.i
            if self.toks[j].kind == "OP" and self.toks[j].value == "-":
                j += 1
            if self.toks[j].kind == "INT":
                k = j + 1
                while (self.toks[k].kind == "OP" and self.toks[k].value in ("..", ",", "-")) or self.toks[
                    k
                ].kind == "INT":
                    k += 1
                if self.toks[k].kind == "OP" and self.toks[k].value == ":":
                    break
            s = self.parse_stmt()
            if s is not None:
                stmts.append(s)
        return stmts

    def parse_for(self):
        t = self.expect_kw("FOR")
        var = self.expect_ident().value
        self.expect_op(":=")
        start = self.parse_expr()
        self.expect_kw("TO")
        end = self.parse_expr()
        step = None
        if self.at_kw("BY"):
            self.advance()
            step = self.parse_expr()
        self.expect_kw("DO")
        body = self.parse_stmts({"END_FOR"})
        self.expect_kw("END_FOR")
        self.semi()
        return A.For(t.line, var, start, end, step, body)

    # -- expressions (IEC precedence, lowest first) -------------------------
    def parse_expr(self):
        return self.parse_or()

    def _binary(self, sub, ops, kw=True):
        left = sub()
        while True:
            t = self.tok
            if (t.kind == "KW" and t.value in ops) or (t.kind == "OP" and t.value in ops):
                op = self.advance().value
                op = "AND" if op == "&" else op
                right = sub()
                left = A.Binary(t.line, op, left, right)
            else:
                return left

    def parse_or(self):
        return self._binary(self.parse_xor, {"OR"})

    def parse_xor(self):
        return self._binary(self.parse_and, {"XOR"})

    def parse_and(self):
        return self._binary(self.parse_eq, {"AND", "&"})

    def parse_eq(self):
        return self._binary(self.parse_cmp, {"=", "<>"})

    def parse_cmp(self):
        return self._binary(self.parse_add, {"<", ">", "<=", ">="})

    def parse_add(self):
        return self._binary(self.parse_mul, {"+", "-"})

    def parse_mul(self):
        return self._binary(self.parse_pow, {"*", "/", "MOD"})

    def parse_pow(self):
        return self._binary(self.parse_unary, {"**"})

    def parse_unary(self):
        t = self.tok
        if self.at_kw("NOT"):
            self.advance()
            return A.Unary(t.line, "NOT", self.parse_unary())
        if self.at_op("-"):
            self.advance()
            return A.Unary(t.line, "-", self.parse_unary())
        if self.at_op("+"):
            self.advance()
            return self.parse_unary()
        return self.parse_primary()

    def parse_primary(self):
        t = self.tok
        if t.kind == "INT":
            self.advance()
            return A.Literal(t.line, t.value, "INT")
        if t.kind == "REAL":
            self.advance()
            return A.Literal(t.line, t.value, "REAL")
        if t.kind == "TIME":
            self.advance()
            return A.Literal(t.line, t.value, "TIME")
        if t.kind == "BOOLLIT":
            self.advance()
            return A.Literal(t.line, t.value, "BOOL")
        if t.kind == "STRING":
            self.advance()
            return A.Literal(t.line, t.value, "STRING")
        if self.at_kw("TRUE", "FALSE"):
            self.advance()
            return A.Literal(t.line, t.value == "TRUE", "BOOL")
        if self.at_op("("):
            self.advance()
            e = self.parse_expr()
            self.expect_op(")")
            return e
        if t.kind == "IDENT":
            self.advance()
            if self.at_op("("):
                return self.parse_call(t)
            if self.at_op("."):
                self.advance()
                m = self.expect_ident()
                return A.Member(t.line, t.value, m.value)
            return A.Name(t.line, t.value)
        if t.kind == "DIRECT":
            self.error("direct addresses (%IX..) can only be used in AT declarations")
        self.error("expected an expression")

    def parse_call(self, name_tok):
        self.expect_op("(")
        args, named = [], {}
        if not self.at_op(")"):
            while True:
                if self.tok.kind == "IDENT" and self.peek().kind == "OP" and self.peek().value == ":=":
                    pname = self.advance().value
                    self.advance()
                    named[pname] = self.parse_expr()
                else:
                    args.append(self.parse_expr())
                if self.at_op(","):
                    self.advance()
                    continue
                break
        self.expect_op(")")
        return A.Call(name_tok.line, name_tok.value, args, named)


def parse(src: str) -> A.Program:
    try:
        toks = tokenize(src)
    except STLexError as e:
        raise STSyntaxError(e.msg, e.line, e.col) from None
    return Parser(toks).parse_file()
