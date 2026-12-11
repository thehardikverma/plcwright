"""The pick-and-place cell: kinematics, robot handshake, plant and scenarios."""

import math

import pytest

from plcwright.cell import KinematicArmDriver, RobotController, RobotState, fk, ik
from plcwright.cell.arm import ARM, LAYOUT, POSES, interpolate, segment_duration
from plcwright.examples import get_example
from plcwright.sim import simulate
from plcwright.st import parse
from plcwright.stations import get_station, station_for_program, station_for_task
from plcwright.stations.pick_place import PickPlacePlant

EXAMPLE = get_example("pick_place_cell").code


def results(code, task=""):
    return {r.name: r for r in simulate(parse(code), get_station("pick_place"), task)}


# ------------------------------------------------------------------ kinematics
@pytest.mark.parametrize("name", list(POSES.poses))
def test_named_poses_round_trip_through_fk(name):
    q = POSES[name]
    target = {
        "home": LAYOUT.home,
        "pick": LAYOUT.pick,
        "bin_a": LAYOUT.bin_a,
        "bin_b": LAYOUT.bin_b,
    }.get(name)
    if target is None:  # approach poses sit `approach` above their base point
        base = {"above_pick": LAYOUT.pick, "above_bin_a": LAYOUT.bin_a, "above_bin_b": LAYOUT.bin_b}[name]
        target = (base[0], base[1], base[2] + LAYOUT.approach)
    assert fk(q) == pytest.approx(target, abs=1e-9)
    assert q[1] + q[2] + q[3] == pytest.approx(math.pi)  # tool points straight down


def test_ik_rejects_unreachable_points():
    with pytest.raises(ValueError, match="out of reach"):
        ik(2.0, 0.0, 0.3)
    with pytest.raises(ValueError, match="outside its limits"):
        ik(0.05, 0.0, 0.0)


def test_pick_zone_and_motion_profile():
    assert POSES.in_pick_zone(POSES["pick"]) and POSES.in_pick_zone(POSES["above_pick"])
    assert not POSES.in_pick_zone(POSES["home"]) and not POSES.in_pick_zone(POSES["bin_a"])
    a, b = POSES["home"], POSES["pick"]
    assert interpolate(a, b, 0) == a and interpolate(a, b, 1) == pytest.approx(b)
    assert interpolate(a, b, 0.5) == pytest.approx(tuple((x + y) / 2 for x, y in zip(a, b)))
    assert segment_duration(a, a) == 0.15
    assert segment_duration(a, b) == pytest.approx(1.5 * abs(b[0] - a[0]) / ARM.max_velocity[0])


def test_kinematic_driver_halts_on_the_spot():
    d = KinematicArmDriver(POSES["home"])
    d.move_to(POSES["pick"], 1.0)
    d.update(0.4)
    q = d.positions()
    assert not d.at_target() and q != POSES["home"]
    d.halt()
    d.update(0.5)
    assert d.positions() == q and d.at_target()


# ------------------------------------------------------------------ robot controller
def run_robot(rc, enable, start, job, seconds):
    for _ in range(int(seconds / 0.01)):
        rc.step(enable, start, job, 0.01)


def test_robot_handshake_and_job():
    placed = []
    rc = RobotController(on_grip=lambda: True, on_release=placed.append)
    assert rc.state is RobotState.DISABLED and not rc.ready
    run_robot(rc, True, False, 0, 0.05)
    assert rc.ready and rc.clear
    run_robot(rc, True, True, 2, 0.05)
    assert rc.busy and rc.job == 2
    run_robot(rc, True, True, 1, 10)  # the job number is latched on the START edge
    assert rc.done and placed == [2] and rc.driver.positions() == pytest.approx(POSES["home"])
    run_robot(rc, True, True, 1, 1)
    assert rc.done  # DONE is held until START drops
    run_robot(rc, True, False, 1, 0.02)
    assert rc.ready and rc.stats.jobs_done == 1 and rc.stats.picks == 1


def test_robot_rejects_bad_job_and_counts_empty_picks():
    rc = RobotController(on_grip=lambda: False)
    run_robot(rc, True, False, 0, 0.05)
    run_robot(rc, True, True, 7, 0.05)
    assert rc.ready and rc.stats.rejected_starts == ["invalid job number 7"]
    run_robot(rc, True, False, 1, 0.02)
    run_robot(rc, True, True, 1, 10)
    assert rc.done and rc.stats.missed_picks == 1 and rc.stats.places == 0


def test_robot_enable_drop_halts_then_rehomes_holding_the_part():
    placed = []
    rc = RobotController(on_grip=lambda: True, on_release=placed.append)
    run_robot(rc, True, False, 0, 0.05)
    run_robot(rc, True, True, 1, 1.4)  # picked, on the way to the bin
    assert rc.holding and rc.busy
    run_robot(rc, False, True, 1, 0.01)
    q = rc.driver.positions()
    run_robot(rc, False, False, 1, 1.0)
    assert rc.state is RobotState.DISABLED and rc.driver.positions() == q and rc.stats.aborted == 1
    run_robot(rc, True, False, 1, 3.0)
    assert rc.ready and rc.holding  # homed with the part still in the gripper
    run_robot(rc, True, True, 1, 5.0)
    assert rc.done and placed == [1] and rc.stats.picks == 1  # second job only placed


# ------------------------------------------------------------------ plant
def test_conveyor_accumulates_at_the_end_stop():
    p = PickPlacePlant()
    p.event("part", red=True)
    for _ in range(300):
        p.step({"CONVEYOR": True}, 10)
    assert "blocked" not in p.event("part")
    for _ in range(600):
        p.step({"CONVEYOR": True}, 10)
    xs = [x for _, x, _ in p.state()["parts"]]
    assert xs == pytest.approx([LAYOUT.belt_stop_x, LAYOUT.belt_stop_x - LAYOUT.part_size])
    s = p.sensors()
    assert s["PART_AT_PICK"] and s["PART_RED"] and s["ROBOT_CLEAR"] and not s["ROBOT_READY"]


def test_infeed_blocked_when_belt_is_full():
    p = PickPlacePlant()
    p.event("part")
    assert "blocked" in p.event("part")
    with pytest.raises(ValueError):
        p.event("nope")


# ------------------------------------------------------------------ station + scenarios
def test_station_detection_and_example_passes():
    assert station_for_task("pick and place robot that sorts red parts into bins").id == "pick_place"
    assert station_for_task("start the conveyor, pause 2 seconds for each box").id == "conveyor"
    assert station_for_program(parse(EXAMPLE)).id == "pick_place"
    res = results(EXAMPLE)
    assert {"power_up", "start_stop", "estop", "pick_cycle", "estop_mid_cycle"} <= set(res)
    assert all(r.passed for r in res.values()), {
        n: [c.detail for c in r.checks if not c.passed] for n, r in res.items()
    }


def test_belt_ignoring_the_robot_zone_is_caught():
    code = EXAMPLE.replace("AND NOT PART_AT_PICK AND ROBOT_CLEAR;", ";")
    res = results(code)
    assert not res["pick_cycle"].passed
    bad = [c for c in res["pick_cycle"].checks if not c.passed]
    assert any("pick zone" in c.name for c in bad)


def test_ignoring_the_colour_sensor_is_caught():
    code = EXAMPLE.replace("IF PART_RED THEN Job := 2; ELSE Job := 1; END_IF;", "Job := 1;")
    res = results(code)
    assert not res["pick_cycle"].passed
    assert "bin B []" in res["pick_cycle"].checks[0].detail


def test_robot_not_disabled_on_estop_is_caught():
    code = EXAMPLE.replace("ROBOT_ENABLE := (Running OR State <> 0) AND NOT E_STOP;", "ROBOT_ENABLE := TRUE;")
    res = results(code)
    assert not res["power_up"].passed and not res["estop_mid_cycle"].passed
    frozen = next(c for c in res["estop_mid_cycle"].checks if "stops dead" in c.name)
    assert not frozen.passed


def test_forgetting_the_held_part_after_estop_is_caught():
    code = EXAMPLE.replace("(PART_AT_PICK OR PART_GRIPPED)", "PART_AT_PICK")
    res = results(code)
    assert res["pick_cycle"].passed and not res["estop_mid_cycle"].passed


def test_no_handshake_scenarios_without_robot_io():
    code = """PROGRAM P
VAR_INPUT START_PB : BOOL; STOP_PB : BOOL; E_STOP : BOOL; PART_AT_PICK : BOOL; END_VAR
VAR_OUTPUT CONVEYOR : BOOL; END_VAR
VAR Run : BOOL; END_VAR
IF E_STOP OR STOP_PB THEN Run := FALSE; ELSIF START_PB THEN Run := TRUE; END_IF;
CONVEYOR := Run AND NOT E_STOP AND NOT PART_AT_PICK;
END_PROGRAM"""
    res = simulate(parse(code), get_station("pick_place"))
    assert {r.name for r in res} == {"power_up", "start_stop", "estop", "estop_blocks_start", "stop_dominant"}
    assert all(r.passed for r in res)
