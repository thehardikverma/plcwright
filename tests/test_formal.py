"""Model checker (plcwright prove): abstraction, properties, counterexamples, replay."""

from pathlib import Path

import pytest

from helpers import conveyor
from plcwright.examples import EXAMPLES, get_example
from plcwright.formal import CheckerError, PropertyError, parse_property, property_from_english, prove
from plcwright.formal.abstract import AbstractTOF, AbstractTON, AbstractTP, Oracle
from plcwright.formal.checker import check, input_domains, parse_value
from plcwright.st import parse

LAB = Path(__file__).parent.parent / "docs" / "lab"


@pytest.mark.parametrize("ex", [e for e in EXAMPLES if not e.unsafe], ids=lambda e: e.id)
def test_builtin_examples_satisfy_station_rules(ex):
    res = prove(ex.code, station=ex.station, time_limit_s=20)
    assert res.ok, [(r.prop.name, r.detail) for r in res.results if not r.ok]
    assert all(g.reachable for g in res.reach)  # not vacuous: the main actuator can actually run


def test_complete_proof_is_reported_as_proof():
    res = prove(get_example("star_delta").code)
    assert res.complete and res.stop_reason == "complete"
    assert {r.status for r in res.results} == {"proved"}
    assert "STARTIMER" in res.timers


def test_unbounded_counter_gives_bounded_result():
    res = prove(get_example("batch_counter").code, max_depth=30)
    assert not res.complete and res.stop_reason == "bounded"
    assert {r.status for r in res.results} == {"bounded"}


def test_unsafe_example_refuted_with_shortest_counterexample():
    res = prove(get_example("unsafe_conveyor").code)
    assert not res.ok and res.stop_reason == "refuted"
    estop = next(r for r in res.results if "E_STOP" in r.prop.text)
    assert estop.status == "violated" and len(estop.counterexample) == 1
    assert estop.counterexample[0].inputs["E_STOP"] is True
    assert estop.counterexample[0].outputs["MOTOR"] is True
    assert estop.confirmed


def test_timer_bug_found_and_confirmed_by_timed_replay():
    """The lab demo passes the normal check but restarts after STOP via a timer."""
    res = prove((LAB / "sorter_restart_bug.st").read_text(encoding="utf-8"))
    bad = [r for r in res.results if r.status == "violated"]
    assert [r.prop.name for r in bad] == ["no unexpected start of MOTOR"]
    cex = bad[0].counterexample
    assert any(s.timer_events for s in cex)
    assert any(s.inputs.get("STOP_PB") for s in cex)
    assert bad[0].confirmed and bad[0].replay[-1].t_ms >= 2000


def test_timer_race_not_confirmed_when_presets_forbid_it():
    # T2 (5 s) can only finish after T1 (1 s) when both start together; the abstraction allows the race.
    code = conveyor(
        """T1(IN := START_PB OR Run, PT := T#1s);
T2(IN := START_PB OR Run, PT := T#5s);
Run := (START_PB OR Run) AND NOT STOP_PB AND NOT E_STOP;
IF T2.Q AND NOT T1.Q THEN Bad := TRUE; END_IF;
MOTOR := Run AND NOT E_STOP AND NOT STOP_PB;""",
        "Run : BOOL; Bad : BOOL; T1 : TON; T2 : TON;",
    )
    res = prove(code, station="none", properties=["NOT BAD"], fixed={"BOX_SENSOR": False})
    r = res.results[0]
    assert r.status == "violated" and r.confirmed is False
    assert "not reproduced" in r.detail


def test_user_properties_and_history_functions():
    code = get_example("motor_start_stop").code
    res = prove(
        code,
        station="none",
        properties=["MOTOR -> EVER(START_PB)", "RISE(MOTOR) -> START_PB", "FALL(MOTOR) -> STOP_PB OR E_STOP"],
    )
    assert res.ok and res.complete
    res = prove(code, station="none", properties=["MOTOR -> PREV(MOTOR)"])  # false: the first start
    assert not res.ok and len(res.results[0].counterexample) == 1


def test_english_specs_are_checked():
    res = prove(
        get_example("star_delta").code,
        station="none",
        specs=["STAR_K and DELTA_K must never be on together", "when E_STOP is pressed, MAIN_K must be off"],
    )
    assert res.ok and [r.prop.origin for r in res.results] == ["spec", "spec"]


def test_reachability_goals_and_dead_outputs():
    code = conveyor("MOTOR := START_PB AND NOT E_STOP;\nRUN_LAMP := FALSE;")
    res = prove(code, station="none", reach=["MOTOR", "RUN_LAMP"])
    assert [g.reachable for g in res.reach] == [True, False]
    assert res.never_on == ["RUN_LAMP"]


def test_assumptions_restrict_inputs():
    code = conveyor("MOTOR := BOX_SENSOR AND NOT START_PB;")
    assert not prove(code, station="none", properties=["NOT MOTOR"]).ok
    assert prove(code, station="none", properties=["NOT MOTOR"], assume=["BOX_SENSOR -> START_PB"]).ok
    with pytest.raises(CheckerError, match="only use inputs"):
        prove(code, station="none", properties=["NOT MOTOR"], assume=["MOTOR"])


def test_numeric_inputs_use_threshold_domains():
    prog = parse(get_example("tank_level").code.replace("LEVEL_LOW  :", "LEVEL_PCT : REAL; LEVEL_LOW  :"))
    doms = input_domains(prog)
    assert doms["LEVEL_LOW"] == [False, True]
    prog2 = parse(conveyor("MOTOR := LVL > 50;", "").replace("BOX_SENSOR : BOOL;", "BOX_SENSOR : BOOL; LVL : INT;"))
    assert input_domains(prog2)["LVL"] == [0, 49, 50, 51]
    assert input_domains(prog2, {"LVL": [7]})["LVL"] == [7]


def test_runtime_error_is_reported():
    code = conveyor("IF START_PB THEN X := 10 / Z; END_IF;\nMOTOR := FALSE;", "X : INT; Z : INT;")
    res = prove(code, station="none", properties=["NOT MOTOR"])
    assert res.results[0].status == "error" and "division by zero" in res.results[0].detail


def test_errors():
    code = get_example("motor_start_stop").code
    with pytest.raises(PropertyError, match="undeclared"):
        prove(code, station="none", properties=["NOPE"])
    with pytest.raises(PropertyError, match="cannot parse"):
        prove(code, station="none", properties=["MOTOR AND"])
    with pytest.raises(PropertyError, match="incomplete"):
        parse_property("-> MOTOR")
    with pytest.raises(PropertyError, match="takes 2"):
        parse_property("SINCE(MOTOR)")
    with pytest.raises(PropertyError, match="could not understand"):
        property_from_english("make it nice")
    with pytest.raises(CheckerError, match="nothing to prove"):
        prove(code, station="none")
    with pytest.raises(CheckerError, match="not an input"):
        prove(code, station="none", properties=["NOT MOTOR"], fixed={"MOTOR": True})
    assert parse_value("on") is True and parse_value("2") == 2 and parse_value("2.5") == 2.5
    with pytest.raises(CheckerError):
        parse_value("x")


def test_too_many_input_combinations():
    decl = "\n".join(f"I{i} : BOOL;" for i in range(13))
    code = f"PROGRAM P\nVAR_INPUT\n{decl}\nEND_VAR\nVAR_OUTPUT Q : BOOL; END_VAR\nQ := I0;\nEND_PROGRAM\n"
    with pytest.raises(CheckerError, match="too many"):
        check(parse(code), [parse_property("Q OR NOT Q")])


def test_oracle_enumerates_all_choice_sequences():
    o = Oracle()
    seen = []
    prefix: list[bool] | None = []
    while prefix is not None:
        o.start(prefix)
        a = o.choose("a")
        b = o.choose("b") if a else None
        seen.append((a, b))
        prefix = o.advance()
    assert seen == [(False, None), (True, False), (True, True)]


def test_abstract_timers_cover_concrete_behaviour():
    o = Oracle()
    ton = AbstractTON("T", o)
    ton.PT = 100
    o.start([True])
    ton.IN = True
    ton.execute(0)
    assert not ton.Q  # cannot elapse on the scan IN rises
    o.start([True])
    ton.execute(10)
    assert ton.Q
    ton.IN = False
    ton.execute(20)
    assert not ton.Q

    tof = AbstractTOF("F", o)
    tof.PT = 100
    tof.IN = True
    tof.execute(0)
    tof.IN = False
    o.start([True])
    tof.execute(10)
    assert tof.Q  # still on in the scan IN falls
    o.start([True])
    tof.execute(20)
    assert not tof.Q

    tp = AbstractTP("P", o)
    tp.PT = 100
    tp.IN = True
    o.start([])
    tp.execute(0)
    assert tp.Q and tp.running
    o.start([True])
    tp.execute(10)
    assert not tp.Q and tp.done
    tp.IN = False
    tp.execute(20)
    assert not tp.done
    zero = AbstractTON("Z", o)
    zero.IN = True
    zero.execute(0)
    assert zero.Q


def test_array_and_struct_state_is_explored_by_value():
    """ARRAY/STRUCT variables are mutable objects; the checker must snapshot and restore them by value."""
    code = """TYPE Hist : STRUCT last : BOOL; count : INT; END_STRUCT; END_TYPE
PROGRAM P
VAR_INPUT START_PB : BOOL; E_STOP : BOOL; END_VAR
VAR_OUTPUT MOTOR : BOOL; END_VAR
VAR presses : ARRAY[1..3] OF BOOL; h : Hist; i : INT; END_VAR
FOR i := 3 TO 2 BY -1 DO
  presses[i] := presses[i - 1];
END_FOR;
presses[1] := START_PB;
h.last := START_PB;
IF START_PB AND h.count < 2 THEN h.count := h.count + 1; END_IF;
(* runs only after three consecutive presses; the bug: E_STOP is ignored on the second press count *)
MOTOR := presses[1] AND presses[2] AND presses[3] AND (NOT E_STOP OR h.count = 2);
END_PROGRAM
"""
    res = prove(code, station="none", properties=["MOTOR -> NOT E_STOP"])
    assert not res.ok
    trace = res.results[0].counterexample
    assert len(trace) == 3 and all(step.inputs["START_PB"] for step in trace)
    fixed = code.replace("(NOT E_STOP OR h.count = 2)", "NOT E_STOP")
    res = prove(fixed, station="none", properties=["MOTOR -> NOT E_STOP", "MOTOR -> START_PB"])
    assert res.ok and res.complete


def test_user_function_block_state_is_rejected_clearly():
    code = """FUNCTION_BLOCK Latch
VAR_INPUT s : BOOL; r : BOOL; END_VAR
VAR_OUTPUT q : BOOL; END_VAR
q := (s OR q) AND NOT r;
END_FUNCTION_BLOCK
PROGRAM P
VAR_INPUT START_PB : BOOL; STOP_PB : BOOL; END_VAR
VAR_OUTPUT MOTOR : BOOL; END_VAR
VAR l : Latch; END_VAR
l(s := START_PB, r := STOP_PB, q => MOTOR);
END_PROGRAM
"""
    with pytest.raises(CheckerError, match="not supported yet"):
        prove(code, station="none", properties=["MOTOR -> NOT STOP_PB"])
