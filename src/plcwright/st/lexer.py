"""Tokenizer for IEC 61131-3 Structured Text.

Every token carries its 1-based line and column so the parser, analyzer and
interpreter can point at the exact spot of a problem."""

from __future__ import annotations

import datetime as _dt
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
    "CONTINUE",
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
    "END_STRUCT",
    "TYPE",
    "END_TYPE",
}

# Elementary type names that may prefix a typed literal (INT#5, WORD#16#FF, REAL#1.5, BOOL#1).
_TYPED_PREFIXES = "BOOL|SINT|INT|DINT|LINT|USINT|UINT|UDINT|ULINT|REAL|LREAL|BYTE|WORD|DWORD|LWORD"


@dataclass
class Token:
    kind: str  # KW, IDENT, INT, REAL, TIME, DATE, TOD, DT, STRING, WSTRING, BOOLLIT, ENUMLIT, DIRECT, OP, EOF
    value: Any
    line: int
    col: int
    text: str = ""

    @property
    def typed(self) -> str | None:
        """The IEC type prefix of a typed literal (`WORD#16#FF` -> 'WORD'), else None."""
        if self.kind in ("INT", "REAL", "BOOLLIT") and "#" in self.text:
            head = self.text.split("#", 1)[0].upper()
            if head not in ("2", "8", "16"):
                return head
        return None

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"Token({self.kind},{self.value!r},L{self.line}:{self.col})"


class STLexError(Exception):
    def __init__(self, msg: str, line: int, col: int):
        super().__init__(f"line {line}:{col}: {msg}")
        self.msg, self.line, self.col = msg, line, col


_TIME_UNITS = {"d": 86_400_000, "h": 3_600_000, "m": 60_000, "s": 1000, "ms": 1}
_TIME_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|d|h|m|s)", re.I)


def parse_time_literal(body: str) -> int:
    """'2s' / '1m30s' / '500ms' / '1.5s' / '1d2h' -> milliseconds (int)."""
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


_EPOCH = _dt.datetime(1970, 1, 1)


def parse_date_literal(body: str) -> int:
    """'2024-01-15' -> milliseconds since 1970-01-01 (midnight)."""
    y, mo, d = (int(x) for x in body.split("-"))
    return round((_dt.datetime(y, mo, d) - _EPOCH).total_seconds() * 1000)


def parse_tod_literal(body: str) -> int:
    """'12:30:15.5' -> milliseconds since midnight."""
    parts = body.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(body)
    h, m = int(parts[0]), int(parts[1])
    s = float(parts[2]) if len(parts) == 3 else 0.0
    if not (0 <= h < 24 and 0 <= m < 60 and 0 <= s < 60):
        raise ValueError(body)
    return round(((h * 60 + m) * 60 + s) * 1000)


def parse_dt_literal(body: str) -> int:
    """'2024-01-15-12:30:00' -> milliseconds since 1970-01-01."""
    m = re.fullmatch(r"(\d+-\d+-\d+)-(.+)", body)
    if not m:
        raise ValueError(body)
    return parse_date_literal(m.group(1)) + parse_tod_literal(m.group(2))


_STRING_ESCAPES = {"$": "$", "'": "'", '"': '"', "L": "\n", "N": "\n", "P": "\f", "R": "\r", "T": "\t"}


def unescape_string(body: str) -> str:
    """Decode IEC string escapes: $$ $' $L $N $P $R $T and $hh (hex)."""
    out, i = [], 0
    while i < len(body):
        c = body[i]
        if c != "$":
            out.append(c)
            i += 1
            continue
        nxt = body[i + 1 : i + 2]
        if nxt.upper() in _STRING_ESCAPES:
            out.append(_STRING_ESCAPES[nxt.upper()])
            i += 2
        elif re.fullmatch(r"[0-9A-Fa-f]{2}", body[i + 1 : i + 3]):
            out.append(chr(int(body[i + 1 : i + 3], 16)))
            i += 3
        else:
            raise ValueError(f"invalid escape '${nxt}' in string literal")
    return "".join(out)


_TOKEN_RE = re.compile(
    rf"""
  (?P<WS>[ \t\r\f\v]+)
 |(?P<NL>\n)
 |(?P<BLOCKCOMMENT>\(\*.*?\*\))
 |(?P<LINECOMMENT>//[^\n]*)
 |(?P<DT>(?:DT|DATE_AND_TIME)\#[0-9]+-[0-9]+-[0-9]+-[0-9]+:[0-9]+(?::[0-9]+(?:\.[0-9]+)?)?)
 |(?P<TOD>(?:TOD|TIME_OF_DAY)\#[0-9]+:[0-9]+(?::[0-9]+(?:\.[0-9]+)?)?)
 |(?P<DATE>(?:D|DATE)\#[0-9]+-[0-9]+-[0-9]+)
 |(?P<TIME>(?:T|TIME|LT|LTIME)\#-?[0-9][0-9_.a-zA-Z]*)
 |(?P<TYPED>(?:{_TYPED_PREFIXES})\#(?:-?[0-9][0-9A-Za-z_.#+-]*|TRUE|FALSE))
 |(?P<ENUMLIT>[A-Za-z_][A-Za-z0-9_]*\#[A-Za-z_][A-Za-z0-9_]*)
 |(?P<BASED>(?:2|8|16)\#[0-9A-Fa-f_]+)
 |(?P<REAL>[0-9][0-9_]*\.[0-9][0-9_]*(?:[eE][+-]?[0-9]+)?)
 |(?P<EXPREAL>[0-9][0-9_]*[eE][+-]?[0-9]+)
 |(?P<INT>[0-9][0-9_]*)
 |(?P<STRING>'(?:\$.|[^'$\n])*')
 |(?P<WSTRING>"(?:\$.|[^"$\n])*")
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
        if b not in ("TRUE", "FALSE", "1", "0"):
            raise ValueError(text)
        return ("BOOL", b in ("TRUE", "1"))
    neg = body.startswith("-")
    if neg:
        body = body[1:]
    if "#" in body:
        base, digits = body.split("#", 1)
        if base not in ("2", "8", "16"):
            raise ValueError(text)
        v = int(digits.replace("_", ""), int(base))
        return ("INT", -v if neg else v)
    if tname in ("REAL", "LREAL"):
        v2 = float(body.replace("_", ""))
        return ("REAL", -v2 if neg else v2)
    v = int(body.replace("_", ""))
    return ("INT", -v if neg else v)


def tokenize(src: str, notes: list | None = None) -> list[Token]:
    """Split ST source into tokens.

    `notes` (if given) collects (line, col, message) for constructs that are
    valid enough to simulate but that matiec rejects (`//` comments, `1E3`,
    `REAL#1`); the analyzer reports them as errors."""
    tokens: list[Token] = []

    def note(msg: str, ln: int, c: int) -> None:
        if notes is not None:
            notes.append((ln, c, msg))

    pos, line, line_start = 0, 1, 0
    n = len(src)
    while pos < n:
        m = _TOKEN_RE.match(src, pos)
        col = pos - line_start + 1
        if not m:
            if src.startswith("(*", pos):
                raise STLexError("unterminated comment: '(*' has no matching '*)'", line, col)
            if src[pos] in "'\"":
                raise STLexError("unterminated string literal (strings must close on the same line)", line, col)
            raise STLexError(f"unexpected character {src[pos]!r}", line, col)
        kind = m.lastgroup
        text = m.group()
        if kind == "NL":
            line += 1
            line_start = m.end()
        elif kind == "WS":
            pass
        elif kind == "LINECOMMENT":
            note("// comments are not supported by matiec; write (* ... *) instead", line, col)
        elif kind == "BLOCKCOMMENT":
            inner = text.find("(*", 2)
            if inner >= 0:
                before = text[:inner]
                raise STLexError(
                    "nested comment: matiec does not allow '(*' inside a comment",
                    line + before.count("\n"),
                    (inner - before.rfind("\n")) if "\n" in before else col + inner,
                )
            nls = text.count("\n")
            if nls:
                line += nls
                line_start = pos + text.rfind("\n") + 1
        elif kind in ("TIME", "DATE", "TOD", "DT"):
            body = text.split("#", 1)[1]
            parser = {
                "TIME": parse_time_literal,
                "DATE": parse_date_literal,
                "TOD": parse_tod_literal,
                "DT": parse_dt_literal,
            }[kind]
            try:
                value = parser(body)
            except ValueError:
                raise STLexError(f"bad {kind} literal {text}", line, col) from None
            tokens.append(Token(kind, value, line, col, text))
        elif kind == "TYPED":
            try:
                k, v = _number_from_typed(text)
            except ValueError:
                raise STLexError(f"bad typed literal {text}", line, col) from None
            if k == "REAL" and not re.search(r"[.eE]", text.split("#", 1)[1]):
                note(f"matiec needs a decimal point in typed REAL literals: write {text}.0", line, col)
            tokens.append(Token(k if k != "BOOL" else "BOOLLIT", v, line, col, text))
        elif kind == "ENUMLIT":
            tname, val = text.split("#", 1)
            tokens.append(Token("ENUMLIT", (tname.upper(), val.upper()), line, col, text))
        elif kind == "BASED":
            base, digits = text.split("#", 1)
            tokens.append(Token("INT", int(digits.replace("_", ""), int(base)), line, col, text))
        elif kind == "REAL":
            tokens.append(Token("REAL", float(text.replace("_", "")), line, col, text))
        elif kind == "EXPREAL":
            mant, _, exp = text.upper().partition("E")
            note(f"matiec needs a decimal point in REAL literals: write {mant}.0E{exp}", line, col)
            tokens.append(Token("REAL", float(text.replace("_", "")), line, col, text))
        elif kind == "INT":
            tokens.append(Token("INT", int(text.replace("_", "")), line, col, text))
        elif kind in ("STRING", "WSTRING"):
            try:
                svalue = unescape_string(text[1:-1])
            except ValueError as e:
                raise STLexError(str(e), line, col) from None
            tokens.append(Token(kind, svalue, line, col, text))
        elif kind == "IDENT":
            up = text.upper()
            tokens.append(Token("KW" if up in KEYWORDS else "IDENT", up, line, col, text))
        elif kind == "DIRECT":
            tokens.append(Token("DIRECT", text.upper(), line, col, text))
        else:
            tokens.append(Token("OP", text, line, col, text))
        pos = m.end()
    tokens.append(Token("EOF", None, line, pos - line_start + 1))
    return tokens
