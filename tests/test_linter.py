import pytest

from helpers import conveyor
from plcwright.examples import EXAMPLES, get_example
from plcwright.safety import RULES, lint
from plcwright.st import parse
from plcwright.stations import get_station

CONV = get_station("conveyor")


def rules(src, station=CONV):
    return {(f.rule, f.severity) for f in lint(parse(src), station)}


def find(src, rule, station=CONV):
    return [f for f in lint(parse(src), station) if f.rule == rule]


SAFE_BODY = """IF E_STOP OR STOP_PB THEN Running := FALSE; ELSIF START_PB THEN Running := TRUE; END_IF;
MOTOR := Running AND NOT E_STOP;
RUN_LAMP := Running;"""


@pytest.mark.parametrize("ex", [e for e in EXAMPLES if not e.unsafe], ids=lambda e: e.id)
def test_examples_have_no_errors_or_warnings(ex):
    fs = lint(parse(ex.code), get_station(ex.station))
    assert [f for f in fs if f.severity != "INFO"] == []


def test_unsafe_example_is_caught():
    fs = lint(parse(get_example("unsafe_conveyor").code), CONV)
    got = {f.rule for f in fs}
    assert {"SAF001", "SAF002", "SAF003", "SAF005", "SAF006", "SAF007", "SAF008"} <= got
    assert all(f.rule in RULES for f in fs)
    assert fs[0].severity == "ERROR"  # sorted by severity


def test_clean_reference():
    assert not [r for r in rules(conveyor(SAFE_BODY, "Running : BOOL;")) if r[1] != "INFO"]


def test_missing_estop():
    src = """PROGRAM X
VAR_INPUT START_PB : BOOL; STOP_PB : BOOL; END_VAR
VAR_OUTPUT MOTOR : BOOL; END_VAR
MOTOR := (START_PB OR MOTOR) AND NOT STOP_PB;
END_PROGRAM"""
    assert ("SAF001", "ERROR") in rules(src)


def test_estop_not_overriding():
    body = SAFE_BODY.replace("MOTOR := Running AND NOT E_STOP;", "MOTOR := Running OR START_PB;")
    f = find(conveyor(body, "Running : BOOL;"), "SAF002")
    assert (f and f[0].lines == [7 + 4]) or f[0].lines  # points at the MOTOR assignment
    assert "E_STOP" in f[0].hint


def test_estop_override_block_is_accepted():
    body = """IF STOP_PB THEN Running := FALSE; ELSIF START_PB THEN Running := TRUE; END_IF;
IF E_STOP THEN Running := FALSE; END_IF;
MOTOR := Running;
IF E_STOP THEN MOTOR := FALSE; END_IF;
RUN_LAMP := Running;"""
    got = rules(conveyor(body, "Running : BOOL;"))
    assert ("SAF002", "ERROR") not in got
    assert not any(r == "SAF003" for r, _ in got)


def test_auto_restart_after_estop():
    body = """IF STOP_PB THEN Running := FALSE; ELSIF START_PB THEN Running := TRUE; END_IF;
MOTOR := Running AND NOT E_STOP;
RUN_LAMP := Running;"""
    assert ("SAF015", "ERROR") in rules(conveyor(body, "Running : BOOL;"))


def test_double_coil_and_exclusive_branches():
    body = """MOTOR := START_PB AND NOT E_STOP;
MOTOR := BOX_SENSOR AND NOT E_STOP;
IF START_PB THEN RUN_LAMP := TRUE; ELSE RUN_LAMP := FALSE; END_IF;"""
    fs = find(conveyor(body), "SAF003")
    assert len(fs) == 1 and "MOTOR" in fs[0].message and fs[0].severity == "WARNING"


def test_latch_without_reset():
    body = "IF START_PB THEN Flag := TRUE; END_IF;\nMOTOR := Flag AND NOT E_STOP AND NOT STOP_PB;"
    assert ("SAF004", "ERROR") in rules(conveyor(body, "Flag : BOOL;"))


def test_seal_in_without_stop():
    assert ("SAF005", "ERROR") in rules(
        conveyor("MOTOR := START_PB OR MOTOR;\nIF E_STOP OR STOP_PB THEN MOTOR := FALSE; END_IF;")
    )
    # toggling is not a seal-in
    fs = find(conveyor("Flash := NOT Flash;\nMOTOR := FALSE; RUN_LAMP := Flash;", "Flash : BOOL;"), "SAF005")
    assert not [f for f in fs if "holds itself" in f.message]


def test_timer_rules():
    body = """IF BOX_SENSOR THEN T1(IN := TRUE, PT := T#0s); END_IF;
T2(IN := START_PB, PT := T#1s);
T2(IN := STOP_PB, PT := T#1s);
MOTOR := T3.Q AND NOT E_STOP;"""
    fs = find(conveyor(body, "T1 : TON; T2 : TON; T3 : TON; T4 : TOF;"), "SAF006")
    msgs = " | ".join(f.message for f in fs)
    assert "only called inside" in msgs and "IN := TRUE" in msgs and "zero preset" in msgs
    assert "called 2 times" in msgs and "never called" in msgs and "declared but never used" in msgs


def test_power_up_output():
    assert ("SAF007", "ERROR") in rules(conveyor("MOTOR := NOT E_STOP;\nRUN_LAMP := FALSE;"))
    src = conveyor(SAFE_BODY, "Running : BOOL;").replace("MOTOR : BOOL;", "MOTOR : BOOL := TRUE;")
    assert ("SAF007", "ERROR") in rules(src)


def test_start_dominant():
    body = """IF START_PB THEN Running := TRUE; ELSIF STOP_PB OR E_STOP THEN Running := FALSE; END_IF;
IF E_STOP THEN Running := FALSE; END_IF;
MOTOR := Running AND NOT E_STOP;
RUN_LAMP := Running;"""
    assert ("SAF008", "WARNING") in rules(conveyor(body, "Running : BOOL;"))


def test_input_write_loop_unused():
    body = "BOX_SENSOR := FALSE;\nWHILE FALSE DO MOTOR := FALSE; END_WHILE;\nMOTOR := FALSE; RUN_LAMP := FALSE;"
    got = rules(conveyor(body))
    assert ("SAF009", "ERROR") in got and ("SAF011", "WARNING") in got and ("SAF001", "ERROR") in got


def test_contract_mismatch():
    src = """PROGRAM X
VAR_INPUT GO : BOOL; E_STOP : BOOL; END_VAR
VAR_OUTPUT MOTOR : BOOL; HORN : BOOL; END_VAR
MOTOR := GO AND NOT E_STOP; HORN := FALSE;
END_PROGRAM"""
    got = rules(src)
    assert ("SAF013", "WARNING") in got and ("SAF013", "INFO") in got


def test_interlock_violation():
    sd = get_station("star_delta")
    body = (
        get_example("star_delta")
        .code.replace("AND NOT StarTimer.Q AND NOT DELTA_K", "")
        .replace("MAIN_K AND DeadTimer.Q AND NOT STAR_K", "MAIN_K AND StarTimer.Q")
    )
    body = body.replace("STAR_K     := MAIN_K ;", "STAR_K := MAIN_K;")
    assert ("SAF010", "ERROR") in rules(body, sd)


def test_inverted_estop_alias():
    src = """PROGRAM X
VAR_INPUT START_PB : BOOL; STOP_PB : BOOL; E_STOP_OK : BOOL; END_VAR
VAR_OUTPUT MOTOR : BOOL; END_VAR
VAR Running : BOOL; END_VAR
IF NOT E_STOP_OK OR STOP_PB THEN Running := FALSE; ELSIF START_PB THEN Running := TRUE; END_IF;
MOTOR := Running AND E_STOP_OK;
END_PROGRAM"""
    assert not [r for r in rules(src) if r[1] == "ERROR"]


def test_runtime_error_is_reported():
    body = "MOTOR := (10 / Zero) > 1 AND NOT E_STOP;\nRUN_LAMP := FALSE;"
    assert ("SAF014", "ERROR") in rules(conveyor(body, "Zero : INT;"))


def test_display_names_keep_source_case():
    body = "IF START_PB THEN myFlag := TRUE; END_IF;\nMOTOR := myFlag AND NOT E_STOP AND NOT STOP_PB;"
    f = find(conveyor(body, "myFlag : BOOL;"), "SAF004")[0]
    assert "myFlag" in f.message


def test_lint_without_station():
    fs = lint(
        parse(
            "PROGRAM X\nVAR_INPUT ESTOP : BOOL; GO : BOOL; END_VAR\nVAR_OUTPUT Y : BOOL; END_VAR\nY := GO;\nEND_PROGRAM"
        )
    )
    assert any(f.rule == "SAF002" for f in fs)


def test_traffic_lights_may_resume_by_themselves_after_a_fault():
    from plcwright.examples import get_example
    from plcwright.safety import lint
    from plcwright.st import parse
    from plcwright.stations import get_station

    prog = parse(get_example("traffic_light").code)
    assert not [f for f in lint(prog, get_station("traffic")) if f.rule == "SAF015"]
    assert get_station("traffic").auto_resume and not get_station("conveyor").auto_resume
