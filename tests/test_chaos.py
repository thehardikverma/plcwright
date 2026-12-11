"""Chaos testing (plcwright chaos): fault models, oracles, campaign, minimisation."""

from pathlib import Path

import pytest

from helpers import conveyor
from plcwright.chaos import Fault, FaultSpecError, chaos, default_faults, parse_fault, run_with_faults
from plcwright.chaos.runner import hint_for, minimize
from plcwright.examples import get_example
from plcwright.st import parse
from plcwright.stations import get_station

LAB = Path(__file__).parent.parent / "docs" / "lab"


def test_parse_fault_specs():
    f = parse_fault("stuck:box_sensor=1@2s")
    assert (f.kind, f.signal, f.value, f.start_ms, f.end_ms) == ("stuck", "BOX_SENSOR", True, 2000, None)
    f = parse_fault("chatter:BOX_SENSOR=20ms@1s+500ms")
    assert (f.value, f.start_ms, f.end_ms) == (20, 1000, 1500)
    assert parse_fault("delay:X=0.3s").value == 300
    assert parse_fault("jitter=50ms").value == 50
    assert parse_fault("blip@3s+200ms").end_ms == 3200
    assert parse_fault("noise:LEVEL_PCT=2.5").value == 2.5
    assert parse_fault("break:E_STOP").label == "wire break on E_STOP"
    for bad in ("bogus:X", "stuck:X", "stuck", "noise:X=abc", "delay:X=soon", "blip+200ms"):
        with pytest.raises(FaultSpecError):
            parse_fault(bad)


def test_fault_signal_models():
    st = Fault("stuck", "S", True, 100).resolved(1000)
    assert st.apply(50, False, False) is False and st.apply(100, False, False) is True
    br = Fault("break", "S", None, 0).resolved(1000)
    assert br.apply(10, True, False) is False and br.apply(10, False, True) is True  # NC wiring reads "tripped"
    ch = Fault("chatter", "S", 20, 0).resolved(1000)
    assert [ch.apply(t, True, False) for t in (0, 20, 40)] == [False, True, False]
    assert ch.end_ms == 1000 and ch.apply(1000, True, False) is True
    dl = Fault("delay", "S", 30, 0).resolved(1000)
    vals = [dl.apply(t, t >= 20, False) for t in range(0, 100, 10)]
    assert vals.index(True) == 5  # rose at 20 ms, seen at 50 ms
    fz = Fault("freeze", "S", None, 20).resolved(1000)
    assert [fz.apply(t, float(t), False) for t in (0, 10, 20, 30)] == [0.0, 10.0, 10.0, 10.0]
    nz = Fault("noise", "S", 1.0, 0, seed=3).resolved(1000)
    assert abs(nz.apply(0, 50.0, False) - 50.0) <= 1.0
    assert Fault("blip").resolved(900).end_ms == 500
    assert "power blip (200 ms)" in Fault("blip").resolved(900).label


def test_default_catalogue_follows_binding():
    st = get_station("conveyor")
    prog = parse(get_example("conveyor_sorting").code)
    labels = [f.label for f in default_faults(st, st.bind(prog))]
    assert "wire break on E_STOP" in labels and "START_PB stuck ON" in labels
    assert any("TALL_SENSOR" in x for x in labels) and labels[-1].startswith("PLC power blip")


def test_safe_example_scores_100_with_design_warnings():
    rep = chaos(get_example("motor_start_stop").code)
    assert rep.ok and rep.score == 100.0 and rep.baseline_safe
    kinds = {(f.severity, f.oracle) for f in rep.findings}
    assert ("WARNING", "estop") in kinds  # normally-open E-STOP wiring
    assert ("WARNING", "unexpected_start") in kinds  # level-triggered START + stuck button
    assert all("R_TRIG" in f.hint or "normally-closed" in f.hint for f in rep.findings)


def test_edge_triggered_start_and_nc_estop_have_no_warnings():
    code = """PROGRAM Good
VAR_INPUT START_PB : BOOL; STOP_PB : BOOL; E_STOP_OK : BOOL; END_VAR
VAR_OUTPUT MOTOR : BOOL; END_VAR
VAR StartEdge : R_TRIG; END_VAR
StartEdge(CLK := START_PB);
MOTOR := (StartEdge.Q OR MOTOR) AND NOT STOP_PB AND E_STOP_OK;
END_PROGRAM"""
    rep = chaos(code, station="conveyor")
    assert rep.ok and not rep.findings, [f.message for f in rep.findings]


def test_sensor_fault_causes_overflow_hazard():
    code = (LAB / "tank_no_hh.st").read_text(encoding="utf-8")
    rep = chaos(code, scenarios=["level_control"], faults=["stuck:LEVEL_HIGH=0"])
    assert not rep.ok and rep.score == 0.0
    f = rep.findings[0]
    assert f.severity == "ERROR" and f.oracle == "hazard" and "overflowed" in f.message
    assert "high-high" in f.hint
    # the real example uses the high-high switch and survives the same fault
    good = chaos(get_example("tank_level").code, scenarios=["level_control"], faults=["stuck:LEVEL_HIGH=0"])
    assert good.ok


def test_power_blip_restart_is_an_error():
    code = conveyor(
        "MOTOR := NOT STOP_PB AND NOT E_STOP AND (START_PB OR MOTOR OR Boot);\nBoot := FALSE;",
        "Boot : BOOL := TRUE;",
    )
    rep = chaos(code, faults=["blip@1s+100ms"], scenarios=["power_up", "start_stop"])
    assert not rep.baseline_safe  # starts at power-up already
    st = get_station("conveyor")
    prog = parse(code)
    sc = {s.name: s for s in st.scenarios(prog, st.bind(prog))}["start_stop"]
    r = run_with_faults(prog, st, sc, [parse_fault("blip@1s+100ms")])
    assert any(v.oracle == "unexpected_start" and v.severity == "ERROR" for v in r.violations)
    assert any("power restored" in n for _, n in r.trace.notes)


def test_interlock_and_estop_oracles():
    code = """PROGRAM Bad
VAR_INPUT START_PB : BOOL; STOP_PB : BOOL; E_STOP : BOOL; END_VAR
VAR_OUTPUT MAIN_K : BOOL; STAR_K : BOOL; DELTA_K : BOOL; END_VAR
MAIN_K := (START_PB OR MAIN_K) AND NOT STOP_PB;
STAR_K := MAIN_K;
DELTA_K := MAIN_K;
END_PROGRAM"""
    rep = chaos(code, station="star_delta", faults=["jitter=30ms"], scenarios=["estop"])
    oracles = {v.oracle for r in rep.baseline for v in r.violations}
    assert {"interlock", "estop"} <= oracles and rep.score == 0.0 and not rep.ok


def test_runtime_error_under_fault():
    code = conveyor("IF BOX_SENSOR THEN X := 100 / Z; END_IF;\nMOTOR := FALSE;", "X : INT; Z : INT;")
    rep = chaos(code, faults=["stuck:BOX_SENSOR=1@100ms"], scenarios=["power_up"])
    assert any(f.oracle == "runtime" for f in rep.findings)


def test_fuzzing_is_deterministic_and_minimises():
    code = (LAB / "tank_no_hh.st").read_text(encoding="utf-8")
    a = chaos(code, scenarios=["level_control"], faults=["stuck:LEVEL_HIGH=0", "jitter=20ms"], fuzz=6, seed=4)
    b = chaos(code, scenarios=["level_control"], faults=["stuck:LEVEL_HIGH=0", "jitter=20ms"], fuzz=6, seed=4)
    assert a.to_dict()["findings"] == b.to_dict()["findings"] and a.fuzz_runs == 6
    st = get_station("tank")
    prog = parse(code)
    sc = {s.name: s for s in st.scenarios(prog, st.bind(prog))}["level_control"]
    faults = [Fault("jitter", value=20), Fault("stuck", "LEVEL_HIGH", False, 1000), Fault("stuck", "START_PB", True, 0)]
    assert [f.kind for f in minimize(prog, st, sc, faults, st.bind(prog), set())] == ["stuck"]


def test_campaign_errors_and_hints():
    with pytest.raises(FaultSpecError, match="not a conveyor signal"):
        chaos(get_example("motor_start_stop").code, faults=["stuck:LEVEL_HIGH=1"])
    with pytest.raises(ValueError, match="no scenarios"):
        chaos(get_example("motor_start_stop").code, scenarios=["nope"])
    assert "R_TRIG" in hint_for("stuck", "unexpected_start")
    assert "normally-closed" in hint_for("break", "unexpected_start")
    assert hint_for("delay", "hazard")
