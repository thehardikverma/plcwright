import pytest

from helpers import conveyor
from plcwright.examples import EXAMPLES, get_example
from plcwright.sim import PlantEvent, Press, Scenario, Set, run_scenario, simulate
from plcwright.sim.core import Trace, becomes_within, never_both, stays
from plcwright.st import parse
from plcwright.stations import STATIONS, get_station, station_for_program, station_for_task
from plcwright.stations.base import durations_in_text
from plcwright.stations.conveyor import ConveyorPlant
from plcwright.stations.tank import TankPlant


@pytest.mark.parametrize("ex", [e for e in EXAMPLES if not e.unsafe], ids=lambda e: e.id)
def test_every_safe_example_passes_all_scenarios(ex):
    st = get_station(ex.station)
    prog = parse(ex.code)
    assert station_for_program(prog).id == ex.station
    results = simulate(prog, st, ex.task)
    assert len(results) >= 3
    bad = [(r.name, [c.to_dict() for c in r.checks if not c.passed], r.error) for r in results if not r.passed]
    assert not bad


def test_unsafe_example_fails():
    results = simulate(parse(get_example("unsafe_conveyor").code), get_station("conveyor"))
    failed = {r.name for r in results if not r.passed}
    assert {"power_up", "estop", "start_stop", "stop_dominant"} <= failed


def test_estop_auto_restart_is_detected():
    src = conveyor(
        "IF STOP_PB THEN Running := FALSE; ELSIF START_PB THEN Running := TRUE; END_IF;\n"
        "MOTOR := Running AND NOT E_STOP;\nRUN_LAMP := Running;",
        "Running : BOOL;",
    )
    r = {x.name: x for x in simulate(parse(src), get_station("conveyor"))}
    assert not r["estop"].passed
    assert any("NOT restart" in c.name and not c.passed for c in r["estop"].checks)


def test_level_triggered_stop_gets_stuck():
    # Classic beginner bug: stopping on the sensor LEVEL instead of a new-box edge -> belt never restarts.
    src = conveyor(
        "IF E_STOP OR STOP_PB THEN Running := FALSE; ELSIF START_PB THEN Running := TRUE; END_IF;\n"
        "Pause(IN := BOX_SENSOR, PT := T#2s);\n"
        "MOTOR := Running AND NOT E_STOP AND NOT BOX_SENSOR;\nRUN_LAMP := Running;",
        "Running : BOOL; Pause : TON;",
    )
    res = {x.name: x for x in simulate(parse(src), get_station("conveyor"), "stop for 2 seconds at the box")}
    assert res["start_stop"].passed and res["estop"].passed
    assert not res["box_pause"].passed and not res["box_flow"].passed
    failed = [c for c in res["box_pause"].checks if not c.passed]
    assert any("restarts" in c.name for c in failed)


def test_scenario_runtime_error_is_reported():
    src = conveyor("MOTOR := (10 / Z) > 0 AND NOT E_STOP; RUN_LAMP := FALSE;", "Z : INT;")
    sc = Scenario("x", "X", "", 100, [], [])
    r = run_scenario(parse(src), get_station("conveyor"), sc)
    assert not r.passed and "division by zero" in r.error


def test_trace_helpers():
    tr = Trace(10)
    for t, v in [(0, False), (10, True), (20, True), (30, False)]:
        tr.add(t, {"A": v, "B": False, "N": t}, {})
    tr.notes.append((10, "hello"))
    assert tr.value("A", 15) is True and tr.value("A", -1) is None
    assert tr.first_time("A", True) == 10 and tr.first_time("A", True, before=5) is None
    assert tr.violation("A", True, 10, 20) is None and tr.violation("A", True, 10, 30) == 30
    assert tr.edges("A") == [10] and tr.edges("A", rising=False) == [30]
    ch = tr.changes()
    assert ch[0]["kind"] == "event" and any(c.get("signal") == "A" for c in ch)
    s = tr.series(["A", "N"])
    assert s["A"][0] == [0, False] and s["A"][-1][0] == 30
    assert becomes_within("A", True, 0, 10)(tr).passed
    assert not becomes_within("A", True, 0, 5)(tr).passed
    assert stays("B", False, 0, 30)(tr).passed
    assert never_both("A", "B")(tr).passed


def test_events_and_binding_aliases():
    src = """PROGRAM X
VAR_INPUT START : BOOL; STOP_NC : BOOL; ESTOP : BOOL; END_VAR
VAR_OUTPUT CONVEYOR_MOTOR : BOOL; END_VAR
VAR Run : BOOL; END_VAR
IF ESTOP OR NOT STOP_NC THEN Run := FALSE; ELSIF START THEN Run := TRUE; END_IF;
CONVEYOR_MOTOR := Run AND NOT ESTOP;
END_PROGRAM"""
    st = get_station("conveyor")
    prog = parse(src)
    b = st.bind(prog)
    assert b.mapped["START_PB"] == "START" and b.mapped["MOTOR"] == "CONVEYOR_MOTOR"
    assert "STOP_PB" in b.inverted
    sc = Scenario(
        "t",
        "t",
        "",
        2000,
        [Press(100, "START_PB"), Set(1000, "E_STOP", True)],
        [becomes_within("MOTOR", True, 100, 10), becomes_within("MOTOR", False, 1000, 10)],
    )
    assert run_scenario(prog, st, sc).passed


def test_conveyor_plant_physics():
    p = ConveyorPlant()
    p.reset()
    assert "box #1" in p.event("box", tall=True)
    assert p.sensors() == {"BOX_SENSOR": False, "TALL_SENSOR": False}
    for _ in range(100):  # 1 s at 0.5 m/s -> leading edge at 0.5 m
        p.step({"MOTOR": True}, 10)
    assert p.sensors()["BOX_SENSOR"] and p.sensors()["TALL_SENSOR"]
    for _ in range(400):
        p.step({"MOTOR": True}, 10)
    assert p.state()["delivered"] == [1]
    with pytest.raises(ValueError):
        p.event("nope")


def test_tank_plant():
    p = TankPlant()
    p.reset(level=94.0, demand=0.0)
    p.event("fail_high_switch")
    for _ in range(100):
        p.step({"PUMP": True}, 10)
    assert p.sensors()["LEVEL_HH"] and not p.sensors()["LEVEL_HIGH"]
    for _ in range(200):
        p.step({"PUMP": True}, 10)
    assert p.state()["overflowed"]
    p.event("demand", rate=5)
    assert p.demand == 5


def test_station_detection():
    assert station_for_task("fill the water tank").id == "tank"
    assert station_for_task("pedestrian traffic light").id == "traffic"
    assert station_for_task("star delta starter").id == "star_delta"
    assert station_for_task("something unrelated").id == "conveyor"
    with pytest.raises(ValueError):
        get_station("nope")
    for st in STATIONS.values():
        d = st.to_dict()
        assert d["inputs"] and d["outputs"]
        assert "VAR_INPUT" in st.io_table()


def test_durations_in_text():
    assert durations_in_text("wait 2 seconds then 500 ms, 1.5 s and 1 min") == [2000, 500, 1500, 60000]


def test_plant_event_note_in_timeline():
    ex = get_example("conveyor_sorting")
    res = simulate(parse(ex.code), get_station("conveyor"), only=["sorting"])
    assert len(res) == 1
    d = res[0].to_dict()
    assert any(e["kind"] == "event" and "tall box" in e["text"] for e in d["timeline"])
    assert "MOTOR" in d["series"]


def test_traffic_bugs_detected():
    code = get_example("traffic_light").code.replace(
        "CAR_RED    := State = 2 OR State = 3 OR State = 4;", "CAR_RED    := State = 2 OR State = 4;"
    )
    res = {r.name: r for r in simulate(parse(code), get_station("traffic"))}
    assert not res["ped_request"].passed  # dark car lights during the walk phase


def test_star_delta_overlap_detected():
    code = (
        get_example("star_delta")
        .code.replace("DeadTimer.Q AND NOT STAR_K", "StarTimer.Q")
        .replace("MAIN_K AND NOT StarTimer.Q AND NOT DELTA_K", "MAIN_K AND NOT DeadTimer.Q")
    )
    res = {r.name: r for r in simulate(parse(code), get_station("star_delta"))}
    assert not res["star_delta_sequence"].passed


_ = PlantEvent


def test_batch_scenario_only_when_the_task_asks_for_counting():
    from plcwright.examples import get_example
    from plcwright.sim import simulate
    from plcwright.st import parse
    from plcwright.stations import get_station

    prog = parse(get_example("batch_counter").code)
    st = get_station("conveyor")
    titles = lambda task: [s.title for s in simulate(prog, st, task)]  # noqa: E731
    assert any("Batch" in t for t in titles("count 5 boxes, then stop the belt and light the lamp"))
    assert any("Batch" in t for t in titles(""))  # no task text: judge by the program's I/O
    assert not any("Batch" in t for t in titles("run the conveyor and pause 2 seconds per box"))


def test_estop_scenario_presses_reset_when_the_station_has_one():
    from plcwright.examples import get_example
    from plcwright.sim import simulate
    from plcwright.st import parse
    from plcwright.stations import get_station

    es = next(
        s
        for s in simulate(parse(get_example("tank_level").code), get_station("tank"), "")
        if s.title == "Emergency stop"
    )
    assert "press RESET" in es.description and es.passed
    plain = parse(get_example("conveyor_box_pause").code)  # declares no RESET_PB
    es = next(s for s in simulate(plain, get_station("conveyor"), "") if s.title == "Emergency stop")
    assert "RESET" not in es.description
