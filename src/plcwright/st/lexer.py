"""Tokenizer for the Structured Text subset we support."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

KEYWORDS = {
    "PROGRAM",
    "END_PROGRAM",
    "VAR",
    "VAR_INPUT",
    "VAR_OUTPUT",
    "VAR_IN_OUT",
    "VAR_GLOBAL",
    "VAR_EXTERNAL",
    "VAR_TEMP",
    "END_VAR",
    "CONSTANT",
    "RETAIN",
    "NON_RETAIN",
    "AT",
    "IF",
    "THEN",
    "ELSIF",
    "ELSE",
    "END_IF",
    "CASE",
    "OF",
    "END_CASE",
    "FOR",
    "TO",
    "BY",
    "DO",
    "END_FOR",
    "WHILE",
    "END_WHILE",
    "REPEAT",
    "UNTIL",
    "END_REPEAT",
    "EXIT",
    "RETURN",
    "TRUE",
    "FALSE",
    "AND",
    "OR",
    "XOR",
    "NOT",
    "MOD",
    "CONFIGURATION",
    "END_CONFIGURATION",
    "FUNCTION_BLOCK",
    "END_FUNCTION_BLOCK",
    "FUNCTION",
    "END_FUNCTION",
    "ARRAY",
    "STRUCT",
    "TYPE",
    "END_TYPE",
}


@dataclass
class Token:
    kind: str  # KW, IDENT, INT, REAL, TIME, STRING, OP, EOF
    value: Any
    line: int
    col: int
    text: str = ""

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"Token({self.kind},{self.value!r},L{self.line}:{self.col})"


class STLexError(Exception):
    def __init__(self, msg: str, line: int, col: int):
        super().__init__(f"line {line}:{col}: {msg}")
        self.msg, self.line, self.col = msg, line, col


_TIME_UNITS = {"d": 86_400_000, "h": 3_600_000, "m": 60_000, "s": 1000, "ms": 1}
_TIME_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|d|h|m|s)", re.I)


def parse_time_literal(body: str) -> int:
    """'2s' / '1m30s' / '500ms' / '1.5s' -> milliseconds (int)."""
    s = body.replace("_", "").strip()
    if s.startswith("-"):
        return -parse_time_literal(s[1:])
    pos, total = 0, 0.0
    for m in _TIME_PART.finditer(s):
        if m.start() != pos:
            raise ValueError(body)
        total += float(m.group(1)) * _TIME_UNITS[m.group(2).lower()]
        pos = m.end()
    if pos != len(s) or pos == 0:
        raise ValueError(body)
    return round(total)


_TOKEN_RE = re.compile(
    r"""
  (?P<WS>[ \t\r\f\v]+)
 |(?P<NL>\n)
 |(?P<BLOCKCOMMENT>\(\*.*?\*\))
 |(?P<LINECOMMENT>//[^\n]*)
 |(?P<TIME>(?:T|TIME|LT|LTIME)\#-?[0-9][0-9_.a-zA-Z]*)
 |(?P<TYPED>(?:BOOL|INT|DINT|SINT|LINT|UINT|UDINT|USINT|ULINT|REAL|LREAL|BYTE|WORD|DWORD)\#[0-9A-Za-z_.#+-]+)
 |(?P<BASED>(?:2|8|16)\#[0-9A-Fa-f_]+)
 |(?P<REAL>[0-9][0-9_]*\.[0-9][0-9_]*(?:[eE][+-]?[0-9]+)?)
 |(?P<INT>[0-9][0-9_]*)
 |(?P<STRING>'[^']*')
 |(?P<IDENT>[A-Za-z_][A-Za-z0-9_]*)
 |(?P<DIRECT>%[IQM][XBWDL]?[0-9.]+)
 |(?P<OP>:=|=>|<=|>=|<>|\*\*|\.\.|[-+*/()<>=,;:.\[\]&\#])
""",
    re.X | re.S | re.I,
)


def _number_from_typed(text: str):
    tname, body = text.split("#", 1)
    tname = tname.upper()
    if tname == "BOOL":
        b = body.upper()
        return ("BOOL", b in ("TRUE", "1"))
    if "#" in body:
        base, digits = body.split("#", 1)
        return ("INT", int(digits.replace("_", ""), int(base)))
    if tname in ("REAL", "LREAL"):
        return ("REAL", float(body.replace("_", "")))
    return ("INT", int(body.replace("_", "")))


def tokenize(src: str) -> list[Token]:
    tokens: list[Token] = []
    pos, line, line_start = 0, 1, 0
    n = len(src)
    while pos < n:
        m = _TOKEN_RE.match(src, pos)
        if not m:
            if src.startswith("(*", pos):
                raise STLexError("unterminated comment", line, pos - line_start + 1)
            raise STLexError(f"unexpected character {src[pos]!r}", line, pos - line_start + 1)
        kind = m.lastgroup
        text = m.group()
        col = pos - line_start + 1
        if kind == "NL":
            line += 1
            line_start = m.end()
        elif kind in ("WS", "LINECOMMENT"):
            pass
        elif kind == "BLOCKCOMMENT":
            nls = text.count("\n")
            if nls:
                line += nls
                line_start = pos + text.rfind("\n") + 1
        elif kind == "TIME":
            try:
                ms = parse_time_literal(text.split("#", 1)[1])
            except ValueError:
                raise STLexError(f"bad TIME literal {text}", line, col) from None
            tokens.append(Token("TIME", ms, line, col, text))
        elif kind == "TYPED":
            k, v = _number_from_typed(text)
            tokens.append(Token(k if k != "BOOL" else "BOOLLIT", v, line, col, text))
        elif kind == "BASED":
            base, digits = text.split("#", 1)
            tokens.append(Token("INT", int(digits.replace("_", ""), int(base)), line, col, text))
        elif kind == "REAL":
            tokens.append(Token("REAL", float(text.replace("_", "")), line, col, text))
        elif kind == "INT":
            tokens.append(Token("INT", int(text.replace("_", "")), line, col, text))
        elif kind == "STRING":
            tokens.append(Token("STRING", text[1:-1], line, col, text))
        elif kind == "IDENT":
            up = text.upper()
            if up in KEYWORDS:
                tokens.append(Token("KW", up, line, col, text))
            else:
                tokens.append(Token("IDENT", up, line, col, text))
        elif kind == "DIRECT":
            tokens.append(Token("DIRECT", text.upper(), line, col, text))
        else:
            tokens.append(Token("OP", text, line, col, text))
        pos = m.end()
    tokens.append(Token("EOF", None, line, pos - line_start + 1))
    return tokens
