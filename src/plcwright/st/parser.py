"""Recursive-descent parser: tokens -> ast.Program.

A source file may contain TYPE blocks, user FUNCTIONs and FUNCTION_BLOCKs and
exactly one PROGRAM (the one the simulator runs). A trailing CONFIGURATION
block is accepted and ignored."""

from __future__ import annotations

from typing import NoReturn

from . import ast as A
from .lexer import STLexError, Token, tokenize
from .types import ELEMENTARY_TYPES, INT_TYPES, TYPE_ALIASES

FB_TYPES = {"TON", "TOF", "TP", "R_TRIG", "F_TRIG", "CTU", "CTD", "CTUD", "SR", "RS"}
VAR_SECTIONS = {"VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "VAR_GLOBAL", "VAR_EXTERNAL", "VAR_TEMP"}
SUBRANGE_BASES = INT_TYPES

__all__ = [
    "ELEMENTARY_TYPES",
    "FB_TYPES",
    "INT_TYPES",
    "VAR_SECTIONS",
    "Parser",
    "STSyntaxError",
    "parse",
    "parse_expression",
]

_BLOCK_ENDS = {
    "END_PROGRAM",
    "END_FUNCTION",
    "END_FUNCTION_BLOCK",
    "END_IF",
    "END_CASE",
    "END_FOR",
    "END_WHILE",
    "END_REPEAT",
    "UNTIL",
    "ELSIF",
    "ELSE",
    "END_VAR",
    "END_TYPE",
    "END_STRUCT",
}
_POU_END = {"PROGRAM": "END_PROGRAM", "FUNCTION": "END_FUNCTION", "FUNCTION_BLOCK": "END_FUNCTION_BLOCK"}


class STSyntaxError(Exception):
    def __init__(self, msg: str, line: int, col: int = 0):
        super().__init__(f"line {line}:{col}: {msg}" if col else f"line {line}: {msg}")
        self.msg, self.line, self.col = msg, line, col


def _norm_type(name: str) -> str:
    return TYPE_ALIASES.get(name, name)


class Parser:
    def __init__(self, tokens: list[Token]):
        self.toks = tokens
        self.i = 0
        self.type_refs: list[A.NamedType] = []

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

    def error(self, msg, tok=None) -> NoReturn:
        tok = tok or self.tok
        found = "end of file" if tok.kind == "EOF" else repr(tok.text or tok.value)
        raise STSyntaxError(f"{msg} (found {found})", tok.line, tok.col)

    def fail(self, msg, tok) -> NoReturn:
        raise STSyntaxError(msg, tok.line, tok.col)

    def expect_kw(self, kw) -> Token:
        if not self.at_kw(kw):
            self.error(f"expected {kw}")
        return self.advance()

    def expect_op(self, op) -> Token:
        if not self.at_op(op):
            self.error(f"expected '{op}'")
        return self.advance()

    def expect_ident(self, what="a name") -> Token:
        if self.tok.kind != "IDENT":
            if self.tok.kind == "KW":
                self.error(f"expected {what}; {self.tok.value} is a reserved keyword")
            self.error(f"expected {what}")
        return self.advance()

    def semi(self):
        if not self.at_op(";"):
            self.error("expected ';'")
        self.advance()

    # -- file ---------------------------------------------------------------
    def parse_file(self) -> A.Program:
        prog: A.Program | None = None
        types: dict = {}
        functions: dict = {}
        fbs: dict = {}
        names: dict[str, Token] = {}

        def claim(tok: Token, what: str):
            if tok.value in names:
                self.fail(f"{what} {tok.text} is already defined (line {names[tok.value].line})", tok)
            names[tok.value] = tok

        while not self.at("EOF"):
            if self.at_kw("PROGRAM"):
                if prog is not None:
                    self.error("only one PROGRAM per file is supported (the simulator runs one program)")
                claim(self.peek(), "PROGRAM")
                pou = self.parse_pou("PROGRAM")
                prog = A.Program(pou.name, pou.decls, pou.body, pou.line, pou.end_line, display=pou.display)
            elif self.at_kw("FUNCTION_BLOCK"):
                claim(self.peek(), "FUNCTION_BLOCK")
                pou = self.parse_pou("FUNCTION_BLOCK")
                fbs[pou.name] = pou
            elif self.at_kw("FUNCTION"):
                claim(self.peek(), "FUNCTION")
                pou = self.parse_pou("FUNCTION")
                functions[pou.name] = pou
            elif self.at_kw("TYPE"):
                for td in self.parse_type_block():
                    if td.name in names:
                        raise STSyntaxError(
                            f"type {td.display} is already defined (line {names[td.name].line})", td.line, td.spec.col
                        )
                    names[td.name] = Token("IDENT", td.name, td.line, td.spec.col, td.display)
                    types[td.name] = td
            elif self.at_kw("CONFIGURATION"):
                self.skip_until_kw("END_CONFIGURATION")
            else:
                self.error("expected PROGRAM, FUNCTION_BLOCK, FUNCTION or TYPE")
        if prog is None:
            raise STSyntaxError("no PROGRAM found (the file needs one PROGRAM ... END_PROGRAM)", 1)
        known = ELEMENTARY_TYPES | FB_TYPES | set(types) | set(fbs)
        for ref in self.type_refs:
            if ref.name not in known:
                hint = ""
                if ref.name in functions:
                    hint = f"; {ref.name} is a FUNCTION, only FUNCTION_BLOCKs can be instantiated"
                raise STSyntaxError(f"unknown or unsupported type {ref.name}{hint}", ref.line, ref.col)
        prog.types, prog.functions, prog.function_blocks = types, functions, fbs
        return prog

    def skip_until_kw(self, kw):
        while not self.at("EOF") and not self.at_kw(kw):
            self.advance()
        self.expect_kw(kw)

    def parse_pou(self, kind: str) -> A.POU:
        start = self.expect_kw(kind)
        ntok = self.expect_ident(f"a {kind} name")
        ret = None
        if kind == "FUNCTION":
            if not self.at_op(":"):
                self.error(f"FUNCTION {ntok.text} needs a result type, e.g. FUNCTION {ntok.text} : INT")
            self.advance()
            ret = self.parse_type_spec(allow_struct=False)
        decls: list = []
        while self.at_kw(*VAR_SECTIONS):
            decls.extend(self.parse_var_block())
        end_kw = _POU_END[kind]
        body = self.parse_stmts({end_kw})
        end = self.expect_kw(end_kw)
        return A.POU(ntok.value, decls, body, start.line, end.line, kind, ret, ntok.text)

    # -- declarations -------------------------------------------------------
    def parse_var_block(self):
        section = self.advance().value
        constant = retain = False
        while self.at_kw("CONSTANT", "RETAIN", "NON_RETAIN"):
            constant = constant or self.tok.value == "CONSTANT"
            retain = retain or self.tok.value == "RETAIN"
            self.advance()
        decls = []
        while not self.at_kw("END_VAR"):
            if self.at("EOF") or (self.tok.kind == "KW" and self.tok.value in _BLOCK_ENDS | VAR_SECTIONS):
                self.error(f"missing END_VAR to close {section}")
            decls.extend(self.parse_decl(section, constant, retain))
        self.expect_kw("END_VAR")
        return decls

    def parse_decl(self, section, constant=False, retain=False, allow_at=True):
        names = [self.expect_ident("a variable name")]
        while self.at_op(","):
            self.advance()
            names.append(self.expect_ident("a variable name"))
        at = None
        if self.at_kw("AT"):
            if not allow_at:
                self.error("AT addresses are not allowed here")
            self.advance()
            if self.tok.kind != "DIRECT":
                self.error("expected a located address like %IX0.0")
            at = self.advance().value
        if not self.at_op(":"):
            self.error(f"expected ':' and a type after {names[-1].text}")
        self.advance()
        spec = self.parse_type_spec(allow_struct=section == "TYPE")
        init = None
        if self.at_op(":="):
            self.advance()
            init = self.parse_initializer()
        self.semi()
        tname = _type_name(spec)
        return [
            A.VarDecl(n.value, section, tname, init, n.line, at, constant, n.text, retain, spec, n.col) for n in names
        ]

    def parse_type_spec(self, allow_struct=False) -> A.TypeSpec:
        t = self.tok
        if self.at_kw("ARRAY"):
            self.advance()
            self.expect_op("[")
            dims = []
            while True:
                lo = self.parse_expr()
                self.expect_op("..")
                hi = self.parse_expr()
                dims.append((lo, hi))
                if self.at_op(","):
                    self.advance()
                    continue
                break
            self.expect_op("]")
            self.expect_kw("OF")
            elem = self.parse_type_spec(allow_struct=False)
            return A.ArraySpec(t.line, dims, elem, col=t.col)
        if self.at_kw("STRUCT"):
            if not allow_struct:
                self.error("declare STRUCT types in a TYPE ... END_TYPE block, then use the type name")
            self.advance()
            fields = []
            while not self.at_kw("END_STRUCT"):
                if self.at("EOF") or self.at_kw("END_TYPE"):
                    self.error("missing END_STRUCT")
                fields.extend(self.parse_decl("STRUCT", allow_at=False))
            self.expect_kw("END_STRUCT")
            if not fields:
                self.fail("a STRUCT needs at least one field", t)
            return A.StructSpec(t.line, fields, col=t.col)
        if self.at_op("("):
            self.advance()
            values, displays = [], []
            while True:
                v = self.expect_ident("an enumeration value")
                if self.at_op(":="):
                    self.error("enumeration values with explicit numbers (A := 1) are not supported by matiec")
                if v.value in values:
                    self.fail(f"enumeration value {v.text} is listed twice", v)
                values.append(v.value)
                displays.append(v.text)
                if self.at_op(","):
                    self.advance()
                    continue
                break
            self.expect_op(")")
            return A.EnumSpec(t.line, values, displays, col=t.col)
        if t.kind == "KW":
            self.error(f"expected a type; {t.value} is a reserved keyword")
        ttok = self.expect_ident("a type name")
        name = _norm_type(ttok.value)
        if name in ("STRING", "WSTRING"):
            length = None
            if self.at_op("[", "("):
                close = "]" if self.advance().value == "[" else ")"
                if self.tok.kind != "INT":
                    self.error("expected the string length, e.g. STRING[20]")
                length = self.advance().value
                self.expect_op(close)
                if length < 1:
                    self.fail("string length must be at least 1", ttok)
            return A.StringType(ttok.line, length, name == "WSTRING", col=ttok.col)
        if self.at_op("(") and name in SUBRANGE_BASES:
            self.advance()
            lo = self.parse_expr()
            self.expect_op("..")
            hi = self.parse_expr()
            self.expect_op(")")
            return A.SubrangeSpec(ttok.line, name, lo, hi, col=ttok.col)
        ref = A.NamedType(ttok.line, name, col=ttok.col)
        self.type_refs.append(ref)
        return ref

    def parse_initializer(self) -> A.Expr:
        t = self.tok
        if self.at_op("["):
            self.advance()
            items = []
            if not self.at_op("]"):
                while True:
                    if self.tok.kind == "INT" and self.peek().kind == "OP" and self.peek().value == "(":
                        count = self.advance().value
                        self.advance()
                        val = None if self.at_op(")") else self.parse_initializer()
                        self.expect_op(")")
                        items.append((count, val))
                    else:
                        items.append((None, self.parse_initializer()))
                    if self.at_op(","):
                        self.advance()
                        continue
                    break
            self.expect_op("]")
            return A.ArrayInit(t.line, items, col=t.col)
        if self.at_op("(") and self.peek().kind == "IDENT" and self.peek(2).kind == "OP" and self.peek(2).value == ":=":
            self.advance()
            fields: dict = {}
            while True:
                f = self.expect_ident("a field name")
                self.expect_op(":=")
                if f.value in fields:
                    self.fail(f"field {f.text} is initialised twice", f)
                fields[f.value] = self.parse_initializer()
                if self.at_op(","):
                    self.advance()
                    continue
                break
            self.expect_op(")")
            return A.StructInit(t.line, fields, col=t.col)
        return self.parse_expr()

    def parse_type_block(self) -> list[A.TypeDecl]:
        self.expect_kw("TYPE")
        out = []
        while not self.at_kw("END_TYPE"):
            if self.at("EOF") or self.at_kw(*VAR_SECTIONS, "PROGRAM", "FUNCTION", "FUNCTION_BLOCK"):
                self.error("missing END_TYPE")
            ntok = self.expect_ident("a type name")
            if not self.at_op(":"):
                self.error(f"expected ':' after type name {ntok.text}")
            self.advance()
            spec = self.parse_type_spec(allow_struct=True)
            init = None
            if self.at_op(":="):
                self.advance()
                init = self.parse_initializer()
            self.semi()
            if isinstance(spec, A.NamedType) and spec.name == ntok.value:
                self.fail(f"type {ntok.text} is defined in terms of itself", ntok)
            out.append(A.TypeDecl(ntok.value, spec, init, ntok.line, ntok.text))
        self.expect_kw("END_TYPE")
        return out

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
                return A.While(t.line, cond, body, col=t.col)
            if kw == "REPEAT":
                self.advance()
                body = self.parse_stmts({"UNTIL"})
                self.expect_kw("UNTIL")
                cond = self.parse_expr()
                self.expect_kw("END_REPEAT")
                self.semi()
                return A.Repeat(t.line, body, cond, col=t.col)
            if kw in ("EXIT", "CONTINUE", "RETURN"):
                self.advance()
                self.semi()
                cls = {"EXIT": A.Exit, "CONTINUE": A.Continue, "RETURN": A.Return}[kw]
                return cls(t.line, col=t.col)
            self.error(f"unexpected keyword {kw}")
        if t.kind != "IDENT":
            self.error("expected a statement")
        if self.peek().kind == "OP" and self.peek().value == "(":
            name = self.advance().value
            return self.parse_fb_call(name, t)
        target = self.parse_target()
        if self.at_op("="):
            self.error("use ':=' for assignment, not '='")
        if self.at_op("=>"):
            self.error("'=>' only binds outputs inside a call, e.g. T1(IN := x, Q => y)")
        if self.at_op("(") and not target.whole:
            self.error(
                f"cannot call {A.format_expr(target.as_expr())}: matiec does not support arrays of function "
                "blocks or FB instances inside a STRUCT; declare each instance as its own variable"
            )
        self.expect_op(":=")
        value = self.parse_expr()
        self.semi()
        return A.Assign(t.line, target, value, col=t.col)

    def parse_target(self) -> A.Target:
        """A variable access usable on the left of ':=' or after '=>'."""
        t = self.expect_ident("a variable name")
        e = self.parse_postfix(A.Name(t.line, t.value, col=t.col))
        return _target_from_expr(e)

    def parse_fb_call(self, name: str, ntok: Token) -> A.FBCall:
        self.expect_op("(")
        inputs: dict = {}
        outputs: dict = {}
        positional: list = []
        if not self.at_op(")"):
            while True:
                if self.tok.kind == "IDENT" and self.peek().kind == "OP" and self.peek().value in (":=", "=>"):
                    ptok = self.advance()
                    op = self.advance().value
                    if ptok.value in inputs or ptok.value in outputs:
                        self.fail(f"parameter {ptok.text} is given twice", ptok)
                    if op == ":=":
                        inputs[ptok.value] = self.parse_expr()
                    else:
                        outputs[ptok.value] = self.parse_target()
                else:
                    if inputs or outputs:
                        self.error("positional arguments must come before named ones")
                    positional.append(self.parse_expr())
                if self.at_op(","):
                    self.advance()
                    continue
                break
        self.expect_op(")")
        self.semi()
        return A.FBCall(ntok.line, name, inputs, outputs, positional, col=ntok.col)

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
        return A.If(t.line, branches, else_body, col=t.col)

    def parse_case_label_value(self):
        t = self.tok
        neg = False
        if self.at_op("-"):
            self.advance()
            neg = True
        if self.tok.kind == "INT":
            v = self.advance().value
            return -v if neg else v
        if neg:
            self.error("expected an integer after '-' in a CASE label")
        if self.tok.kind == "IDENT":
            return self.advance().value  # enumeration value, resolved by the analyzer/interpreter
        if self.tok.kind == "ENUMLIT":
            tname, val = self.advance().value
            return f"{tname}#{val}"
        if self.tok.kind in ("REAL", "STRING", "TIME"):
            self.fail("CASE labels must be integer or enumeration constants", t)
        self.error("expected a CASE label (integer or enumeration value)")

    def _at_case_label(self) -> bool:
        j = self.i
        first = self.toks[j]
        if not (first.kind in ("INT", "IDENT", "ENUMLIT") or (first.kind == "OP" and first.value == "-")):
            return False
        while True:
            tk = self.toks[j]
            if tk.kind in ("INT", "IDENT", "ENUMLIT") or (tk.kind == "OP" and tk.value in ("..", ",", "-")):
                j += 1
                continue
            return tk.kind == "OP" and tk.value == ":"

    def parse_case(self):
        t = self.expect_kw("CASE")
        sel = self.parse_expr()
        self.expect_kw("OF")
        branches, else_body = [], None
        while not self.at_kw("END_CASE", "ELSE"):
            if self.at("EOF"):
                self.error("missing END_CASE")
            if not self._at_case_label():
                self.error("expected a CASE label such as 1:, 2..5: or IDLE:")
            ltok = self.tok
            labels = []
            while True:
                lo = self.parse_case_label_value()
                hi = lo
                if self.at_op(".."):
                    self.advance()
                    hi = self.parse_case_label_value()
                    if isinstance(lo, int) and isinstance(hi, int) and lo > hi:
                        self.fail(f"empty CASE range {lo}..{hi} (the lower bound comes first)", ltok)
                labels.append((lo, hi))
                if self.at_op(","):
                    self.advance()
                    continue
                break
            self.expect_op(":")
            body = self.parse_case_body()
            branches.append(A.CaseBranch(labels, body, ltok.line))
        if self.at_kw("ELSE"):
            self.advance()
            else_body = self.parse_stmts({"END_CASE"})
        self.expect_kw("END_CASE")
        self.semi()
        return A.Case(t.line, sel, branches, else_body, col=t.col)

    def parse_case_body(self):
        """Statements until the next 'label:' / ELSE / END_CASE."""
        stmts = []
        while True:
            if self.at_kw("END_CASE", "ELSE"):
                break
            if self.at("EOF"):
                self.error("missing END_CASE")
            if self._at_case_label():
                break
            s = self.parse_stmt()
            if s is not None:
                stmts.append(s)
        return stmts

    def parse_for(self):
        t = self.expect_kw("FOR")
        var = self.expect_ident("the FOR loop variable").value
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
        return A.For(t.line, var, start, end, step, body, col=t.col)

    # -- expressions (IEC precedence, lowest first) -------------------------
    def parse_expr(self):
        return self.parse_or()

    def _binary(self, sub, ops):
        left = sub()
        while True:
            t = self.tok
            if (t.kind == "KW" and t.value in ops) or (t.kind == "OP" and t.value in ops):
                op = self.advance().value
                op = "AND" if op == "&" else op
                right = sub()
                left = A.Binary(t.line, op, left, right, col=t.col)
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
        return self._binary(self.parse_unary, {"*", "/", "MOD"})

    def parse_unary(self):
        t = self.tok
        if self.at_kw("NOT"):
            self.advance()
            return A.Unary(t.line, "NOT", self.parse_unary(), col=t.col)
        if self.at_op("-"):
            self.advance()
            operand = self.parse_unary()
            if isinstance(operand, A.Literal) and operand.type in ("INT", "REAL") and operand.typed is None:
                return A.Literal(t.line, -operand.value, operand.type, col=t.col)
            return A.Unary(t.line, "-", operand, col=t.col)
        if self.at_op("+"):
            self.advance()
            return self.parse_unary()
        return self.parse_pow()

    def parse_pow(self):
        # '**' binds tighter than unary minus/NOT (IEC 61131-3 operator table); left-associative.
        left = self.parse_primary()
        while self.at_op("**"):
            t = self.advance()
            right = self.parse_unary() if self.at_op("-", "+") or self.at_kw("NOT") else self.parse_primary()
            left = A.Binary(t.line, "**", left, right, col=t.col)
        return left

    def parse_primary(self):
        t = self.tok
        if t.kind in ("INT", "REAL"):
            self.advance()
            return A.Literal(t.line, t.value, t.kind, t.typed, col=t.col)
        if t.kind in ("TIME", "DATE", "TOD", "DT", "STRING", "WSTRING"):
            self.advance()
            return A.Literal(t.line, t.value, t.kind, col=t.col)
        if t.kind == "BOOLLIT":
            self.advance()
            return A.Literal(t.line, t.value, "BOOL", "BOOL", col=t.col)
        if t.kind == "ENUMLIT":
            self.advance()
            return A.EnumLiteral(t.line, t.value[0], t.value[1], col=t.col)
        if self.at_kw("TRUE", "FALSE"):
            self.advance()
            return A.Literal(t.line, t.value == "TRUE", "BOOL", col=t.col)
        if self.at_op("("):
            self.advance()
            e = self.parse_expr()
            self.expect_op(")")
            return e
        if t.kind == "IDENT":
            self.advance()
            if self.at_op("("):
                return self.parse_call(t)
            return self.parse_postfix(A.Name(t.line, t.value, col=t.col))
        if t.kind == "DIRECT":
            self.error("direct addresses (%IX..) can only be used in AT declarations")
        if t.kind == "KW":
            self.error(f"expected an expression; {t.value} is a reserved keyword")
        self.error("expected an expression")

    def parse_postfix(self, e: A.Expr) -> A.Expr:
        while True:
            if self.at_op("."):
                dot = self.advance()
                if self.tok.kind == "INT":
                    self.fail("bit access like x.3 is not supported by matiec; use SHR() and AND", dot)
                m = self.expect_ident("a member name after '.'")
                if isinstance(e, A.Name):
                    e = A.Member(e.line, e.name, m.value, col=e.col)
                else:
                    e = A.FieldAccess(e.line, e, m.value, col=e.col)
            elif self.at_op("["):
                self.advance()
                idx = [self.parse_expr()]
                while self.at_op(","):
                    self.advance()
                    idx.append(self.parse_expr())
                self.expect_op("]")
                e = A.Index(e.line, e, idx, col=e.col)
            else:
                return e

    def parse_call(self, name_tok):
        self.expect_op("(")
        args, named, outputs = [], {}, {}
        if not self.at_op(")"):
            while True:
                if self.tok.kind == "IDENT" and self.peek().kind == "OP" and self.peek().value in (":=", "=>"):
                    ptok = self.advance()
                    op = self.advance().value
                    if ptok.value in named or ptok.value in outputs:
                        self.fail(f"parameter {ptok.text} is given twice", ptok)
                    if op == ":=":
                        named[ptok.value] = self.parse_expr()
                    else:
                        outputs[ptok.value] = self.parse_target()
                else:
                    if named or outputs:
                        self.error("positional arguments must come before named ones")
                    args.append(self.parse_expr())
                if self.at_op(","):
                    self.advance()
                    continue
                break
        self.expect_op(")")
        return A.Call(name_tok.line, name_tok.value, args, named, outputs, col=name_tok.col)


def _type_name(spec: A.TypeSpec) -> str:
    if isinstance(spec, A.NamedType):
        return spec.name
    if isinstance(spec, A.StringType):
        return "WSTRING" if spec.wide else "STRING"
    if isinstance(spec, A.SubrangeSpec):
        return spec.base
    if isinstance(spec, A.ArraySpec):
        return "ARRAY"
    if isinstance(spec, A.StructSpec):
        return "STRUCT"
    if isinstance(spec, A.EnumSpec):
        return "ENUM"
    return "?"  # pragma: no cover


def _target_from_expr(e: A.Expr) -> A.Target:
    if isinstance(e, A.Name):
        return A.Target(e.name)
    if isinstance(e, A.Member):
        return A.Target(e.base, e.member)
    root = A.root_name(e)
    assert root is not None
    return A.Target(root, None, e)


def parse(src: str) -> A.Program:
    notes: list = []
    try:
        toks = tokenize(src, notes)
    except STLexError as e:
        raise STSyntaxError(e.msg, e.line, e.col) from None
    prog = Parser(toks).parse_file()
    prog.compat_notes = notes
    return prog


def parse_expression(src: str) -> A.Expr:
    """Parse a standalone expression or variable path such as `RECIPE[2].SPEED`."""
    try:
        toks = tokenize(src)
    except STLexError as e:
        raise STSyntaxError(e.msg, e.line, e.col) from None
    p = Parser(toks)
    expr = p.parse_expr()
    if not p.at("EOF"):
        p.error("unexpected text after the expression")
    return expr
