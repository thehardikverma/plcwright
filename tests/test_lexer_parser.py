import pytest

from plcwright.st import STSyntaxError, parse, tokenize
from plcwright.st import ast as A
from plcwright.st.lexer import parse_time_literal


@pytest.mark.parametrize(
    "text,ms",
    [
        ("2s", 2000),
        ("500ms", 500),
        ("1m30s", 90_000),
        ("1.5s", 1500),
        ("1h", 3_600_000),
        ("1d2h", 93_600_000),
        ("1_000ms", 1000),
    ],
)
def test_time_literals(text, ms):
    assert parse_time_literal(text) == ms


def test_bad_time_literal():
    with pytest.raises(ValueError):
        parse_time_literal("2x")


def test_tokens_case_insensitive_and_comments():
    toks = tokenize("if Motor then (* multi\nline *) x := T#2s; // trailing\nEND_IF;")
    kinds = [(t.kind, t.value) for t in toks]
    assert ("KW", "IF") in kinds and ("IDENT", "MOTOR") in kinds and ("TIME", 2000) in kinds
    end_if = next(t for t in toks if t.value == "END_IF")
    assert end_if.line == 3


def test_typed_and_based_literals():
    toks = tokenize("16#FF INT#5 BOOL#1 REAL#2.5 1.0e3")
    assert [t.value for t in toks[:-1]] == [255, 5, True, 2.5, 1000.0]


def test_parse_program_structure():
    p = parse(
        """PROGRAM Demo
VAR_INPUT a, b : BOOL; END_VAR
VAR_OUTPUT q : BOOL; n : INT := 3; END_VAR
VAR t : TON; c : CONSTANT_LIKE_NAME_IS_FINE_AS_IDENT_NOT; END_VAR
END_PROGRAM""".replace("c : CONSTANT_LIKE_NAME_IS_FINE_AS_IDENT_NOT;", "c : INT;")
    )
    assert p.name == "DEMO"
    assert [d.name for d in p.section("VAR_INPUT")] == ["A", "B"]
    assert p.decl("n").init.value == 3
    assert p.decl("t").type_name == "TON"
    assert p.decl("a").display == "a"


def test_parse_statements():
    p = parse(
        """PROGRAM X
VAR i : INT; s : INT; b : BOOL; t : TON; END_VAR
t(IN := b, PT := T#1s, Q => b);
IF b THEN s := 1; ELSIF NOT b THEN s := 2; ELSE s := 3; END_IF;
CASE s OF 1, 2: s := 0; 3..5: s := 1; ELSE s := 9; END_CASE;
FOR i := 1 TO 10 BY 2 DO s := s + i; END_FOR;
WHILE FALSE DO EXIT; END_WHILE;
REPEAT s := s - 1; UNTIL s < 0 END_REPEAT;
RETURN;
END_PROGRAM"""
    )
    kinds = [type(s).__name__ for s in p.body]
    assert kinds == ["FBCall", "If", "Case", "For", "While", "Repeat", "Return"]
    case = p.body[2]
    assert case.branches[0].labels == [(1, 1), (2, 2)] and case.branches[1].labels == [(3, 5)]
    assert p.body[0].outputs["Q"].name == "B"


def test_precedence():
    p = parse("PROGRAM X\nVAR a : BOOL; END_VAR\na := 1 + 2 * 3 = 7 AND NOT FALSE OR FALSE;\nEND_PROGRAM")
    e = p.body[0].value
    assert isinstance(e, A.Binary) and e.op == "OR"
    assert e.left.op == "AND" and e.left.left.op == "="


@pytest.mark.parametrize(
    "src,line,fragment",
    [
        ("PROGRAM X\nVAR a : BOOL; END_VAR\na := TRUE\nEND_PROGRAM", 4, "expected ';'"),
        ("PROGRAM X\nVAR a : BOOL; END_VAR\na = TRUE;\nEND_PROGRAM", 3, "use ':='"),
        ("PROGRAM X\nVAR a : FOO; END_VAR\nEND_PROGRAM", 2, "unknown or unsupported type"),
        ("PROGRAM X\nVAR a : ARRAY[0..1] INT; END_VAR\nEND_PROGRAM", 2, "expected OF"),
        ("PROGRAM X\nVAR a : BOOL; END_VAR\nIF a THEN a := FALSE;\nEND_PROGRAM", 4, "END_IF"),
        ("FUNCTION_BLOCK F\nEND_FUNCTION_BLOCK", 1, "no PROGRAM"),
        ("", 1, "no PROGRAM"),
        ("PROGRAM X\nVAR t : TON; END_VAR\nt(IN := TRUE, FALSE);\nEND_PROGRAM", 3, "positional arguments"),
        ("PROGRAM X\nVAR a : BOOL; END_VAR\na := 'x;\nEND_PROGRAM", 3, "unterminated string"),
        ("PROGRAM X\nVAR a : BOOL; END_VAR\na := 1 ? 2;\nEND_PROGRAM", 3, "unexpected character"),
    ],
)
def test_syntax_errors_have_line_numbers(src, line, fragment):
    with pytest.raises(STSyntaxError) as ei:
        parse(src)
    assert ei.value.line == line
    assert fragment in ei.value.msg


def test_configuration_block_is_ignored():
    p = parse(
        "PROGRAM P\nVAR a : BOOL; END_VAR\na := TRUE;\nEND_PROGRAM\n"
        "CONFIGURATION C RESOURCE R ON PLC TASK t(INTERVAL := T#10ms); PROGRAM i WITH t : P; END_RESOURCE "
        "END_CONFIGURATION"
    )
    assert p.name == "P"


def test_walk_helpers():
    p = parse(
        "PROGRAM X\nVAR a : BOOL; b : BOOL; END_VAR\nIF a THEN IF b THEN a := NOT b; END_IF; END_IF;\nEND_PROGRAM"
    )
    depths = [d for _, d, _ in A.walk_stmts(p.body)]
    assert depths == [0, 1, 2]
    inner = list(A.walk_stmts(p.body))[-1][0]
    assert {type(e).__name__ for e in A.walk_expr(inner.value)} == {"Unary", "Name"}
