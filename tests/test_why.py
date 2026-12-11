"""why: shortest way to turn an output ON, or a proof that nothing can, with the blockers."""

from pathlib import Path

import pytest

from plcwright.examples import get_example
from plcwright.formal import CheckerError
from plcwright.formal.why import conditions_for, expr_text, why_not
from plcwright.st import parse

TANK = get_example("tank_level").code
FIXED = (Path(__file__).parent.parent / "docs" / "lab" / "sorter_fixed.st").read_text()


def test_reachable_shortest_witness():
    r = why_not(TANK, "PUMP")
    assert r.verdict == "reachable" and r.ok and len(r.witness) == 1
    assert r.witness[0].inputs["START_PB"] and r.witness[0].outputs["PUMP"]
    assert r.reached_at_ms == 10
    assert r.to_dict()["verdict"] == "reachable" and not r.blockers


def test_reachable_through_a_timer_reports_real_time():
    r = why_not(FIXED, "MOTOR", initial={"PAUSED": True}, fixed={"BOX_SENSOR": True})
    assert r.verdict == "reachable" and r.reached_at_ms == 2010 and r.replay


def test_impossible_with_blockers():
    r = why_not(TANK, "PUMP", initial={"HHLATCH": True}, fixed={"RESET_PB": False})
    assert r.verdict == "impossible" and not r.ok
    texts = {(b.text, b.ever_true) for b in r.blockers}
    assert ("HHLATCH", True) in texts and ("RESET_PB", False) in texts
    hh = next(b for b in r.blockers if b.text == "HHLATCH")
    assert hh.writes == "PUMP" and hh.line == 43 and hh.level == 0
    assert r.to_dict()["blockers"][0]["condition"]


def test_stuck_input_is_reported_as_blocker():
    r = why_not(TANK, "PUMP", fixed={"LEVEL_HH": True})
    assert r.verdict == "impossible"
    assert any(b.text == "LEVEL_HH" and b.ever_true and not b.ever_false for b in r.blockers)


def test_mutually_exclusive_parts_have_no_single_blocker():
    r = why_not(TANK, "PUMP AND LEVEL_HIGH")
    assert r.verdict == "impossible" and r.blockers == []


def test_bounded_and_errors():
    assert why_not(TANK, "ALARM AND NOT LEVEL_HH", max_depth=1).verdict == "unknown"
    with pytest.raises(CheckerError):
        why_not(TANK, "EVER(PUMP)")
    with pytest.raises(CheckerError):
        why_not(TANK, "PUMP AND")


def test_conditions_and_expr_text():
    prog = parse(TANK)
    conds = conditions_for(prog, {"PUMP"})
    texts = [c.text for c in conds]
    assert "FILLING" in texts and "HHLATCH" in texts and "AUTOMODE" in texts
    assert all(c.level >= 0 for c in conds)
    e = (
        parse(
            "PROGRAM P VAR_INPUT A : BOOL; B : INT; END_VAR VAR_OUTPUT Q : BOOL; END_VAR\n"
            "Q := NOT (A AND B > 3) OR MAX(B, 2) = 5; END_PROGRAM"
        )
        .body[0]
        .value
    )
    assert expr_text(e) == "NOT (A AND (B > 3)) OR (MAX(B, 2) = 5)"
