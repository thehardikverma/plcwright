"""diff-prove: equivalence checking of two program versions on the product machine."""

from pathlib import Path

import pytest

from plcwright.examples import get_example
from plcwright.formal import CheckerError
from plcwright.formal.equiv import auto_scan, diff_prove, timer_presets
from plcwright.st import parse

LAB = Path(__file__).parent.parent / "docs" / "lab"
BUG = (LAB / "sorter_restart_bug.st").read_text()
FIXED = (LAB / "sorter_fixed.st").read_text()


def test_refactoring_is_proved_equivalent():
    refac = BUG.replace(
        "MOTOR    := Running AND NOT Paused AND NOT E_STOP AND NOT STOP_PB;",
        "MOTOR    := NOT (NOT Running OR Paused OR E_STOP OR STOP_PB);",
    )
    assert refac != BUG
    r = diff_prove(BUG, refac)
    assert r.verdict == "equivalent" and r.ok and not r.differences
    assert r.compared == ["MOTOR", "RUN_LAMP"] and r.mode == "abstract"
    assert any("same-named timers elapse together" in n for n in r.notes)
    assert r.to_dict()["verdict"] == "equivalent"


def test_bug_fix_difference_is_shortest_and_confirmed():
    r = diff_prove(BUG, FIXED)
    assert r.verdict == "different" and not r.ok
    by = {d.output: d for d in r.differences}
    motor = by["MOTOR"]
    assert len(motor.trace) == 3 and motor.confirmed
    assert motor.at.outputs["OLD.MOTOR"] is True and motor.at.outputs["NEW.MOTOR"] is False
    assert motor.trace[1].inputs["STOP_PB"] and motor.trace[2].timer_events
    assert motor.replay[-1].t_ms == 2010  # the real 2 s pause
    assert r.differences[0].output == "RUN_LAMP"  # sorted shortest first
    d = r.to_dict()["differences"][1]
    assert d["old"] is True and d["new"] is False and d["scans"] == 3


def test_ignore_and_allow():
    r = diff_prove(BUG, FIXED, ignore=["RUN_LAMP"])
    assert [d.output for d in r.differences] == ["MOTOR"] and r.ignored == ["RUN_LAMP"]
    # the versions only differ once their internal latches disagree (STOP pressed during the pause)
    r = diff_prove(BUG, FIXED, allow=["OLD.RUNNING <> NEW.RUNNING"])
    assert r.verdict == "different" and r.differences[0].at.outputs["NEW.MOTOR"]  # ...then the pauses diverge
    r = diff_prove(BUG, FIXED, allow=["OLD.RUNNING <> NEW.RUNNING", "OLD.PAUSED <> NEW.PAUSED"])
    assert r.verdict == "equivalent", r.differences
    with pytest.raises(CheckerError, match="unknown name"):
        diff_prove(BUG, FIXED, allow=["NOPE"])
    with pytest.raises(CheckerError, match="no such variable"):
        diff_prove(BUG, FIXED, allow=["OLD.NOPE"])
    with pytest.raises(CheckerError, match="not an output"):
        diff_prove(BUG, FIXED, ignore=["NOPE"])


def test_changed_preset_switches_to_exact_timing():
    slow = FIXED.replace("T#2s", "T#3s")
    assert timer_presets(parse(slow)) == {"PAUSETMR": {3000}}
    r = diff_prove(FIXED, slow, ignore=["RUN_LAMP"])
    assert r.mode == "exact" and r.scan_ms == 100 and r.verdict == "different"
    d = r.differences[0]
    assert d.at.t_ms == 2100 and d.at.outputs["OLD.MOTOR"] and not d.at.outputs["NEW.MOTOR"]
    assert any("preset changed" in n for n in r.notes)
    # abstract on request: equivalent for any preset
    assert diff_prove(FIXED, slow, mode="abstract").verdict == "equivalent"


def test_auto_scan_and_outputs_only_on_one_side():
    assert auto_scan([{2000}, {3000}]) == 100 and auto_scan([{250}]) == 50 and auto_scan([{"?"}]) == 10
    extra = FIXED.replace("    RUN_LAMP : BOOL;\n", "    RUN_LAMP : BOOL;\n    BUSY : BOOL;\n").replace(
        "RUN_LAMP := Running;", "RUN_LAMP := Running;\nBUSY := Paused;"
    )
    r = diff_prove(FIXED, extra)
    assert r.only_new == ["BUSY"] and r.verdict == "equivalent"


def test_different_inputs_and_programs():
    a = get_example("motor_start_stop").code
    other = "PROGRAM P VAR_INPUT X : BOOL; END_VAR VAR_OUTPUT Y : BOOL; END_VAR Y := X; END_PROGRAM"
    with pytest.raises(CheckerError, match="no output in common"):
        diff_prove(a, other)
    r = diff_prove(a, a, fixed={"STOP_PB": False})
    assert r.verdict == "equivalent" and r.inputs["STOP_PB"] == [False]
    with pytest.raises(CheckerError, match="--fix"):
        diff_prove(a, a, fixed={"NOPE": True})
    assert diff_prove(a, a, max_depth=0).verdict == "bounded"
