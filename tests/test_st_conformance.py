"""IEC 61131-3 Structured Text conformance suite.

Every program in tests/conformance/*.st starts with a block comment holding a
small script that drives the simulator:

    set NAME = VALUE       write an input (or any variable path)
    scan [N]               run N scans (default 1) at the current time
    advance MS             move the clock forward MS milliseconds, then scan once
    expect PATH = VALUE    check a variable, array element or field after the last scan
    warm_restart           power cycle keeping RETAIN variables
    cold_restart           power cycle resetting everything
    runtime_error TEXT     the next scan must fail with a runtime error mentioning TEXT

VALUE is an ST literal (TRUE, 16#FF, 2.5, 'text', T#...) or a Python-style list
for whole arrays. The same programs must compile with matiec (the CI matiec job
runs the tests named *matiec*), so the simulator and the real compiler are held
to one shared set of programs.

tests/conformance/errors/*.st are programs that must be rejected. Their header
lists the diagnostics the built-in analyzer has to produce:

    ERROR CODE LINE[:COL] [text the message must contain]
    WARNING CODE LINE[:COL] [text]
    SYNTAX LINE[:COL] [text the message must contain]

and matiec must reject them too, unless the header says `matiec-accepts` (the
few cases where matiec lets an invalid program through to C).
"""

from __future__ import annotations

import ast as pyast
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import matiec_diff
from plcwright.compiler import compile_check, find_iec2c
from plcwright.examples import EXAMPLES
from plcwright.st import analyze, parse
from plcwright.st import ast as A
from plcwright.st.interpreter import Interpreter, STRuntimeError
from plcwright.st.parser import STSyntaxError, parse_expression
from plcwright.st.types import to_python

HERE = Path(__file__).parent / "conformance"
PROGRAMS = sorted(HERE.glob("*.st"))
ERRORS = sorted((HERE / "errors").glob("*.st"))
HAS_MATIEC = find_iec2c() is not None


@dataclass
class Script:
    steps: list = field(default_factory=list)


_COMMANDS = {
    "set",
    "scan",
    "advance",
    "expect",
    "warm_restart",
    "cold_restart",
    "runtime_error",
    "ERROR",
    "WARNING",
    "SYNTAX",
}


def _header(path: Path) -> list[str]:
    text = path.read_text()
    m = re.match(r"\s*\(\*(.*?)\*\)", text, re.S)
    assert m, f"{path.name}: missing header comment"
    lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip()]
    # The description comes first; the script starts at the first command line.
    for i, ln in enumerate(lines):
        if ln.split()[0] in _COMMANDS:
            return lines[i:]
    return []


def _value(text: str):
    text = text.strip()
    if text.startswith("["):
        return pyast.literal_eval(re.sub(r"\bTRUE\b", "True", re.sub(r"\bFALSE\b", "False", text)))
    e = parse_expression(text)
    if isinstance(e, A.Literal):
        return e.value
    if isinstance(e, A.EnumLiteral):
        return e.value
    if isinstance(e, A.Name):  # a bare enumeration value
        return e.name
    raise AssertionError(f"unsupported expectation value {text!r}")


def _same(got, want) -> bool:
    if isinstance(want, float) or isinstance(got, float):
        return math.isclose(float(got), float(want), rel_tol=1e-6, abs_tol=1e-9)
    if isinstance(want, list):
        return len(got) == len(want) and all(_same(g, w) for g, w in zip(got, want))
    return got == want


def run_script(path: Path) -> int:
    """Execute a conformance program's script; returns the number of checks made."""
    interp = Interpreter(parse(path.read_text()))
    now = 0
    checks = 0
    for ln in _header(path):
        cmd, _, rest = ln.partition(" ")
        if cmd == "set":
            name, _, val = rest.partition("=")
            interp.set(name.strip(), _value(val))
        elif cmd == "scan":
            for _ in range(int(rest or 1)):
                interp.scan(now)
        elif cmd == "advance":
            now += int(rest)
            interp.scan(now)
        elif cmd == "expect":
            name, _, val = rest.partition("=")
            got = to_python(interp.get(name.strip()))
            want = _value(val)
            assert _same(got, want), f"{path.name}: {ln} -> got {got!r}"
            checks += 1
        elif cmd == "warm_restart":
            interp.warm_restart()
        elif cmd == "cold_restart":
            interp.cold_restart()
        elif cmd == "runtime_error":
            with pytest.raises(STRuntimeError) as exc:
                interp.scan(now)
            assert rest.strip().lower() in exc.value.msg.lower(), exc.value.msg
            checks += 1
        else:
            raise AssertionError(f"{path.name}: unknown script command {ln!r}")
    assert checks, f"{path.name}: script checks nothing"
    return checks


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: p.stem)
def test_conformance_program_runs(path):
    run_script(path)


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: p.stem)
def test_conformance_program_is_clean(path):
    issues = analyze(parse(path.read_text()))
    assert [i for i in issues if i.severity == "ERROR"] == [], issues


@pytest.mark.skipif(not matiec_diff.available(), reason="needs matiec (scripts/build_matiec.sh) and gcc")
@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: p.stem)
def test_conformance_simulator_matches_matiec_c(path):
    """Scan for scan, the simulator must compute exactly what matiec's generated C computes."""
    problems = matiec_diff.compare(path.read_text(), _header(path), _value)
    assert problems == [], "\n".join(problems[:20])


@pytest.mark.skipif(not matiec_diff.available(), reason="needs matiec (scripts/build_matiec.sh) and gcc")
@pytest.mark.parametrize("ex", EXAMPLES, ids=lambda e: e.id)
def test_examples_simulator_matches_matiec_c(ex):
    """The shipped examples, driven by 60 scans of seeded random inputs and irregular time steps."""
    problems = matiec_diff.compare(ex.code, matiec_diff.random_script(ex.code), _value)
    assert problems == [], "\n".join(problems[:20])


@pytest.mark.skipif(not HAS_MATIEC, reason="matiec not built (scripts/build_matiec.sh)")
@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: p.stem)
def test_conformance_program_compiles_with_matiec(path):
    r = compile_check(path.read_text())
    assert r.backend == "matiec" and r.ok, [(m.line, m.message) for m in r.messages]


def _expected_errors(path: Path) -> list[tuple[str, str, int, int | None, str]]:
    out = []
    for ln in _header(path):
        m = re.match(r"(ERROR|WARNING)\s+(ST\d{3})\s+(\d+)(?::(\d+))?\s*(.*)$", ln)
        if m:
            out.append((m[1], m[2], int(m[3]), int(m[4]) if m[4] else None, m[5]))
            continue
        m = re.match(r"SYNTAX\s+(\d+)(?::(\d+))?\s*(.*)$", ln)
        assert m, f"{path.name}: bad expectation {ln!r}"
        out.append(("SYNTAX", "", int(m[1]), int(m[2]) if m[2] else None, m[3]))
    assert out, f"{path.name}: no expectations"
    return out


@pytest.mark.parametrize("path", ERRORS, ids=lambda p: p.stem)
def test_conformance_error_is_reported_precisely(path):
    src = path.read_text()
    for kind, code, line, col, text in _expected_errors(path):
        if kind == "SYNTAX":
            with pytest.raises(STSyntaxError) as exc:
                parse(src)
            assert exc.value.line == line, str(exc.value)
            assert col is None or exc.value.col == col, str(exc.value)
            assert text.lower() in exc.value.msg.lower(), str(exc.value)
            continue
        issues = analyze(parse(src))
        hits = [i for i in issues if i.code == code and i.line == line and (col is None or i.col == col)]
        assert hits, f"{path.name}: expected {code} at {line}:{col}, got {[i.to_dict() for i in issues]}"
        assert any(text.lower() in i.message.lower() for i in hits), [i.message for i in hits]
        assert all(i.severity == kind for i in hits)


def _matiec_rejects(path: Path) -> bool:
    """Programs with an ERROR/SYNTAX expectation, except the few matiec lets through (marked matiec-accepts)."""
    return "matiec-accepts" not in path.read_text() and any(k != "WARNING" for k, *_ in _expected_errors(path))


MATIEC_REJECTS = [p for p in ERRORS if _matiec_rejects(p)]


@pytest.mark.skipif(not HAS_MATIEC, reason="matiec not built (scripts/build_matiec.sh)")
@pytest.mark.parametrize("path", MATIEC_REJECTS, ids=lambda p: p.stem)
def test_conformance_error_is_rejected_by_matiec(path):
    r = compile_check(path.read_text())
    assert r.backend == "matiec" and not r.ok, "matiec accepted a program the analyzer rejects"
