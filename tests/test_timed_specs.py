"""Timed properties (HELD / RESPONDS), their English forms and exact-timing mode."""

import pytest

from plcwright.examples import get_example
from plcwright.formal import CheckerError, PropertyError, parse_property, property_from_english, prove
from plcwright.formal.props import Evaluator, monitor_init

TANK = get_example("tank_level").code
STAR = get_example("star_delta").code
MOTOR = get_example("motor_start_stop").code


@pytest.mark.parametrize(
    "sentence,formal",
    [
        ("after START_PB, MOTOR is on within 100 ms", "RESPONDS(START_PB, MOTOR, 100)"),
        (
            "after START_PB is pressed, MOTOR is on within 0.1 s unless E_STOP or STOP_PB is pressed",
            "RESPONDS((START_PB) AND NOT (E_STOP OR STOP_PB), MOTOR, 100, E_STOP OR STOP_PB)",
        ),
        ("when E_STOP is pressed, MOTOR must be off within 20 ms", "RESPONDS(E_STOP, NOT MOTOR, 20)"),
        ("if LEVEL_HIGH for 2 s then ALARM", "HELD(LEVEL_HIGH, 2000) -> ALARM"),
        ("If LEVEL_LOW is off for 1.5 seconds then PUMP is on", "HELD(NOT LEVEL_LOW, 1500) -> PUMP"),
        ("if LEVEL_HIGH is on for 2 s, ALARM must be on within 500 ms", "RESPONDS(HELD(LEVEL_HIGH, 2000), ALARM, 500)"),
        ("PUMP must never be on for more than 1 min", "NOT HELD(PUMP, 60001)"),
    ],
)
def test_english_timed_patterns(sentence, formal):
    p = property_from_english(sentence)
    assert p.text == formal and p.timed


def test_unreadable_unless_clause():
    with pytest.raises(PropertyError):
        property_from_english("after START_PB, MOTOR is on within 1 s unless the cat sits on it")


def test_held_and_responds_semantics():
    held = parse_property("HELD(X, 30)")
    call = held.monitors[0]
    assert monitor_init(call) == -1
    mon: dict = {}
    seen = []
    for x in [True, True, True, True, False, True]:
        ev = Evaluator({"X": x}, {}, mon, 10)
        seen.append(bool(ev.eval(held.expr)))
        mon = ev.new_monitors
    assert seen == [False, False, False, True, False, False]  # TRUE once X has been on for 30 ms

    resp = parse_property("RESPONDS(T, R, 20)")
    mon = {id(resp.monitors[0]): monitor_init(resp.monitors[0])}
    out = []
    for t, r in [(True, False), (False, False), (False, False), (False, False)]:
        ev = Evaluator({"T": t, "R": r}, {"T": False}, mon, 10)
        out.append(bool(ev.eval(resp.expr)))
        mon = ev.new_monitors
    assert out == [True, True, True, False]  # 30 ms without a response breaks the 20 ms bound


def test_parse_checks_for_timed_functions():
    for bad in ["HELD(X)", "HELD(X, Y)", "HELD(X, -5)", "RESPONDS(A, B)", "RESPONDS(A, B, 1, 2, 3)"]:
        with pytest.raises(PropertyError):
            parse_property(bad)
    assert parse_property("HELD(X, T#2s)").monitors[0].args[1].value == 2000


def test_timed_specs_proved_and_refuted_exactly():
    r = prove(
        MOTOR,
        station="none",
        specs=[
            "after START_PB, MOTOR is on within 100 ms unless E_STOP or STOP_PB is pressed",
            "after START_PB, MOTOR is on within 100 ms",
        ],
    )
    assert r.mode == "exact" and r.complete
    assert [x.status for x in r.results] == ["proved", "violated"]
    assert any("exact timing" in n for n in r.notes)
    bad = r.results[1]
    assert bad.confirmed and bad.counterexample[-1].t_ms == 10 * len(bad.counterexample)


def test_star_delta_changeover_time():
    spec = "after START_PB, DELTA_K is on within {} s unless E_STOP or STOP_PB or OVERLOAD"
    ok = prove(STAR, station="none", specs=[spec.format(6)], scan_ms=100)
    assert ok.results[0].status == "proved"
    late = prove(STAR, station="none", specs=[spec.format(4)], scan_ms=100)
    v = late.results[0]
    assert v.status == "violated" and v.counterexample[-1].t_ms > 4000


def test_long_timed_spec_gets_enough_depth():
    r = prove(TANK, station="none", specs=["PUMP must never be on for more than 2 s"], scan_ms=100)
    assert r.results[0].status == "violated" and r.results[0].counterexample[-1].t_ms > 2000


def test_initial_state_and_mode_errors():
    r = prove(TANK, station="none", properties=["NOT PUMP"], initial={"HHLATCH": True}, fixed={"RESET_PB": False})
    assert r.results[0].status == "proved" and r.initial == {"HHLATCH": True}
    with pytest.raises(CheckerError, match="exact"):
        prove(TANK, station="none", properties=["HELD(PUMP, 100) -> ALARM"], mode="abstract")
    with pytest.raises(CheckerError, match="use --fix"):
        prove(TANK, station="none", properties=["NOT PUMP"], initial={"LEVEL_HH": True})
    with pytest.raises(CheckerError, match="not a variable"):
        prove(TANK, station="none", properties=["NOT PUMP"], initial={"NOPE": True})
    with pytest.raises(CheckerError, match="positive"):
        prove(TANK, station="none", properties=["NOT PUMP"], scan_ms=0, mode="exact")
