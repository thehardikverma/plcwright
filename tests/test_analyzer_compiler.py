import pytest

from plcwright.compiler import compile_check, find_iec2c
from plcwright.compiler.matiec import builtin_check
from plcwright.examples import EXAMPLES
from plcwright.st import analyze, parse

HAS_MATIEC = find_iec2c() is not None


def codes(src):
    return {(i.code, i.line) for i in analyze(parse(src))}


def test_analyzer_finds_semantic_errors():
    src = """PROGRAM X
VAR_INPUT a : BOOL; END_VAR
VAR n : INT; r : REAL; t : TON; c : INT; c2 : INT; END_VAR
b := TRUE;
n := TRUE;
r := 1;
IF n THEN n := 1; END_IF;
t(FOO := TRUE);
n := t.ZZ;
n := t;
a := t.Q AND 3;
n := FOO(1);
n := t(IN := TRUE);
CASE a OF 1: n := 1; END_CASE;
END_PROGRAM"""
    found = codes(src)
    for code, line in [
        ("ST001", 4),
        ("ST008", 5),
        ("ST008", 6),
        ("ST006", 7),
        ("ST005", 8),
        ("ST005", 9),
        ("ST004", 10),
        ("ST008", 11),
        ("ST011", 12),
        ("ST010", 13),
        ("ST007", 14),
    ]:
        assert (code, line) in found, (code, line, found)


def test_analyzer_duplicates_and_constants():
    src = "PROGRAM X\nVAR a : BOOL; a : BOOL; END_VAR\nVAR CONSTANT k : INT := 3; END_VAR\nk := 4;\nEND_PROGRAM"
    found = codes(src)
    assert ("ST002", 2) in found and ("ST009", 4) in found


@pytest.mark.parametrize("ex", EXAMPLES, ids=lambda e: e.id)
def test_examples_are_semantically_clean(ex):
    assert analyze(parse(ex.code)) == []


def test_builtin_fallback(monkeypatch):
    monkeypatch.setenv("MATIEC_PATH", "/nonexistent")
    r = compile_check("PROGRAM X\nVAR a : BOOL; END_VAR\na := b;\nEND_PROGRAM", use_matiec=False)
    assert not r.ok and r.backend == "builtin"
    assert r.messages[0].line == 3
    assert "disabled" in r.backend_note
    r = compile_check("PROGRAM X\nVAR a : BOOL; END_VAR\na := TRUE\nEND_PROGRAM", use_matiec=False)
    assert not r.ok and r.messages[0].line == 4


def test_builtin_check_ok():
    assert builtin_check(EXAMPLES[0].code) == []


@pytest.mark.skipif(not HAS_MATIEC, reason="matiec not built (scripts/build_matiec.sh)")
class TestMatiec:
    @pytest.mark.parametrize("ex", EXAMPLES, ids=lambda e: e.id)
    def test_examples_compile(self, ex):
        r = compile_check(ex.code)
        assert r.backend == "matiec" and r.ok, r.messages

    def test_error_with_location(self):
        r = compile_check("PROGRAM X\nVAR a : BOOL; END_VAR\na := b;\nEND_PROGRAM\n")
        assert not r.ok and r.messages[0].line == 3 and r.messages[0].source == "matiec"

    def test_error_without_column(self):
        r = compile_check("PROGRAM X\nVAR a : BOOL; END_VAR\nIF a THEN a := 1 END_IF;\nEND_PROGRAM\n")
        assert not r.ok and r.messages[0].line == 3

    def test_no_temp_paths_leak(self):
        r = compile_check("PROGRAM X\nVAR a : BOOL; END_VAR\na := b;\nEND_PROGRAM\n")
        assert "/tmp" not in r.raw_output

    def test_matiec_path_env(self, monkeypatch):
        exe = find_iec2c()
        monkeypatch.setenv("MATIEC_PATH", str(exe.parent))
        assert find_iec2c() == exe
