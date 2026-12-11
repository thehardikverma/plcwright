import pytest

from plcwright.st import Interpreter, STRuntimeError, parse
from plcwright.st.stdlib import CTD, CTU, CTUD, F_TRIG, R_TRIG, RS, SR, TOF, TON, TP, convert


def run_expr(expr: str, typ: str = "INT"):
    p = parse(f"PROGRAM X\nVAR r : {typ}; END_VAR\nr := {expr};\nEND_PROGRAM")
    it = Interpreter(p)
    it.scan(0)
    return it.get("r")


@pytest.mark.parametrize(
    "expr,typ,val",
    [
        ("1 + 2 * 3", "INT", 7),
        ("(1 + 2) * 3", "INT", 9),
        ("7 / 2", "INT", 3),
        ("-7 / 2", "INT", -3),
        ("7 MOD 3", "INT", 1),
        ("-7 MOD 3", "INT", -1),
        ("2 ** 3", "REAL", 8.0),
        ("7.0 / 2.0", "REAL", 3.5),
        ("TRUE AND NOT FALSE", "BOOL", True),
        ("TRUE XOR TRUE", "BOOL", False),
        ("3 <> 4", "BOOL", True),
        ("MAX(3, 9, 4)", "INT", 9),
        ("MIN(3, 9)", "INT", 3),
        ("LIMIT(0, 120, 100)", "INT", 100),
        ("LIMIT(MN := 0, IN := -5, MX := 100)", "INT", 0),
        ("SEL(TRUE, 1, 2)", "INT", 2),
        ("ABS(-4)", "INT", 4),
        ("INT_TO_REAL(3)", "REAL", 3.0),
        ("REAL_TO_INT(2.6)", "INT", 3),
        ("T#1s + T#500ms", "TIME", 1500),
        ("16#10 + 1", "INT", 17),
        ("NOT 0", "INT", -1),
    ],
)
def test_expressions(expr, typ, val):
    assert run_expr(expr, typ) == val


def test_runtime_errors():
    with pytest.raises(STRuntimeError) as ei:
        run_expr("1 / 0")
    assert ei.value.line == 3
    with pytest.raises(STRuntimeError):
        run_expr("FOO(1)")
    p = parse("PROGRAM X\nVAR i : INT; END_VAR\nWHILE TRUE DO i := i + 1; END_WHILE;\nEND_PROGRAM")
    with pytest.raises(STRuntimeError, match="watchdog"):
        Interpreter(p).scan(0)


def test_state_persists_between_scans_and_case_for():
    p = parse(
        """PROGRAM X
VAR n : INT; s : INT; i : INT; out : INT; END_VAR
n := n + 1;
CASE n OF 1: s := 10; 2..3: s := 20; ELSE s := 99; END_CASE;
out := 0;
FOR i := 1 TO 4 DO
  IF i = 3 THEN EXIT; END_IF;
  out := out + i;
END_FOR;
END_PROGRAM"""
    )
    it = Interpreter(p)
    seen = []
    for k in range(4):
        it.scan(k * 10)
        seen.append(it.get("s"))
    assert seen == [10, 20, 20, 99]
    assert it.get("out") == 3


def test_repeat_and_return():
    p = parse(
        "PROGRAM X\nVAR i : INT; z : INT; END_VAR\nREPEAT i := i + 1; UNTIL i >= 3 END_REPEAT;\nRETURN;\nz := 5;\nEND_PROGRAM"
    )
    it = Interpreter(p)
    it.scan(0)
    assert it.get("i") == 3 and it.get("z") == 0


def test_fb_call_in_program_and_member_access():
    p = parse(
        "PROGRAM X\nVAR_INPUT go : BOOL; END_VAR\nVAR_OUTPUT q : BOOL; e : TIME; END_VAR\nVAR t : TON; END_VAR\n"
        "t(IN := go, PT := T#100ms, ET => e);\nq := t.Q;\nEND_PROGRAM"
    )
    it = Interpreter(p)
    it.set("go", True)
    for t in range(0, 120, 10):
        it.scan(t)
    assert it.get("q") is True and it.get("e") == 100 and it.get("t.ET") == 100
    with pytest.raises(KeyError):
        it.set("nope", 1)


def tick(fb, t, **inputs):
    for k, v in inputs.items():
        setattr(fb, k, v)
    fb.execute(t)
    return fb


def test_ton():
    t = TON()
    tick(t, 0, IN=True, PT=100)
    assert not t.Q and t.ET == 0
    tick(t, 90)
    assert not t.Q and t.ET == 90
    tick(t, 100)
    assert t.Q and t.ET == 100
    tick(t, 500)
    assert t.ET == 100
    tick(t, 510, IN=False)
    assert not t.Q and t.ET == 0


def test_tof():
    t = TOF()
    tick(t, 0, IN=False, PT=100)
    assert not t.Q
    tick(t, 10, IN=True)
    assert t.Q
    tick(t, 20, IN=False)
    assert t.Q
    tick(t, 110)
    assert t.Q
    tick(t, 120)
    assert not t.Q


def test_tp():
    t = TP()
    tick(t, 0, IN=True, PT=100)
    assert t.Q
    tick(t, 50, IN=False)
    assert t.Q  # pulse is not shortened
    tick(t, 100)
    assert not t.Q
    tick(t, 110, IN=True)
    assert t.Q


def test_edges_counters_bistables():
    r, f = R_TRIG(), F_TRIG()
    assert tick(r, 0, CLK=True).Q and not tick(r, 10, CLK=True).Q
    tick(f, 0, CLK=True)
    assert tick(f, 10, CLK=False).Q and not tick(f, 20, CLK=False).Q
    c = CTU()
    for k in range(6):
        tick(c, k, CU=k % 2 == 0, PV=3)
    assert c.CV == 3 and c.Q
    tick(c, 9, R=True)
    assert c.CV == 0 and not c.Q
    d = CTD()
    tick(d, 0, LD=True, PV=2)
    tick(d, 1, LD=False, CD=True)
    tick(d, 2, CD=False)
    tick(d, 3, CD=True)
    assert d.CV == 0 and d.Q
    ud = CTUD()
    tick(ud, 0, CU=True, PV=1)
    assert ud.QU and ud.CV == 1
    tick(ud, 1, CU=False, CD=True)
    assert ud.QD
    tick(ud, 2, LD=True)
    assert ud.CV == 1
    tick(ud, 3, R=True)
    assert ud.CV == 0
    sr, rs = SR(), RS()
    assert tick(sr, 0, S1=True, R=True).Q1  # set dominant
    assert not tick(rs, 0, S=True, R1=True).Q1  # reset dominant
    assert tick(rs, 1, S=True, R1=False).Q1 and tick(rs, 2, S=False).Q1


def test_conversions():
    assert convert("INT_TO_BOOL", 2) is True
    assert convert("BOOL_TO_INT", True) == 1
    assert convert("INT_TO_STRING", 5) == "5"
    assert convert("DINT_TO_TIME", 7) == 7000  # matiec counts seconds
    assert convert("TIME_TO_DINT", 2500) == 2


def test_bad_fb_usage():
    p = parse("PROGRAM X\nVAR t : TON; a : BOOL; END_VAR\na := t;\nEND_PROGRAM")
    with pytest.raises(STRuntimeError, match="function block"):
        Interpreter(p).scan(0)
    p = parse("PROGRAM X\nVAR t : TON; a : BOOL; END_VAR\nt(FOO := TRUE);\nEND_PROGRAM")
    with pytest.raises(STRuntimeError, match="no input FOO"):
        Interpreter(p).scan(0)
    p = parse("PROGRAM X\nVAR a : BOOL; END_VAR\nIF 1 THEN a := TRUE; END_IF;\nEND_PROGRAM")
    with pytest.raises(STRuntimeError, match="BOOL"):
        Interpreter(p).scan(0)
