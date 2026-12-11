"""Regression scenarios saved from prove / why / diff-prove / chaos findings, and their replay."""

import json
from pathlib import Path

import pytest

from plcwright.chaos import chaos, parse_fault
from plcwright.examples import get_example
from plcwright.formal import prove
from plcwright.formal.checker import Step
from plcwright.formal.equiv import diff_prove
from plcwright.formal.why import why_not
from plcwright.regress import (
    FORMAT,
    RegressionError,
    collect,
    from_chaos,
    from_check,
    from_diff,
    from_why,
    golden_outputs,
    inputs_scenario,
    load,
    regress,
    save,
    schedule_from_steps,
    slug,
)

LAB = Path(__file__).parent.parent / "docs" / "lab"
BUG = (LAB / "sorter_restart_bug.st").read_text()
FIXED = (LAB / "sorter_fixed.st").read_text()
TANK = get_example("tank_level").code


def test_fault_spec_round_trips():
    for spec in [
        "stuck:BOX_SENSOR=1@2s",
        "break:E_STOP",
        "chatter:BOX_SENSOR=20ms@1s+1s",
        "delay:X=300ms",
        "freeze:LEVEL_PCT@5s",
        "noise:LEVEL_PCT=5",
        "jitter=50ms",
        "blip@3s+200ms",
    ]:
        f = parse_fault(spec).resolved(9000)
        g = parse_fault(f.spec)
        assert (g.kind, g.signal, g.value, g.start_ms, g.end_ms) == (f.kind, f.signal, f.value, f.start_ms, f.end_ms)
    assert parse_fault("stuck:A=0@1s").spec == "stuck:A=0@1000ms"


def test_schedule_and_golden():
    steps = [
        Step({"A": True, "B": False}, [], {"Q": True}, None),
        Step({"A": True, "B": False}, [], {"Q": True}, None),
        Step({"A": False, "B": False}, [], {"Q": False}, None),
    ]
    segs, duration = schedule_from_steps(steps, 10)
    assert segs == [{"at_ms": 10, "set": {"A": True, "B": False}}, {"at_ms": 30, "set": {"A": False}}]
    assert duration == 30
    assert golden_outputs(steps, 10) == [{"at_ms": 10, "outputs": {"Q": True}}, {"at_ms": 30, "outputs": {"Q": False}}]
    assert slug("No unexpected start of MOTOR!") == "no_unexpected_start_of_motor"


def test_prove_finding_becomes_a_scenario_that_fails_on_the_bug_only(tmp_path):
    scns, skipped = from_check(prove(BUG))
    assert len(scns) == 1 and not skipped
    scn = scns[0]
    assert scn["format"] == FORMAT and scn["kind"] == "inputs" and scn["duration_ms"] == 2010
    path = save(scn, tmp_path)
    assert save(scn, tmp_path).name.endswith("_2.json")  # never overwrites
    assert load(path)["expect"] == scn["expect"]
    bug = regress(BUG, [path])[0]
    assert not bug.passed and "broken at t = 2010 ms" in bug.message and bug.at_ms == 2010
    assert regress(FIXED, [path])[0].passed


def test_why_and_diff_scenarios(tmp_path):
    w = why_not(FIXED, "MOTOR", initial={"PAUSED": True}, fixed={"BOX_SENSOR": True})
    (scn,), _ = from_why(w)
    assert scn["expect_reach"] == "MOTOR" and scn["initial"] == {"PAUSED": True}
    save(scn, tmp_path)
    assert from_why(why_not(TANK, "PUMP", fixed={"LEVEL_HH": True}))[0] == []
    d = diff_prove(BUG, FIXED)
    scns, _ = from_diff(d)
    assert {s["name"] for s in scns} == {"diff MOTOR", "diff RUN_LAMP"}
    for s in scns:
        save(s, tmp_path)
    on_fixed = regress(FIXED, [tmp_path])
    assert all(r.passed for r in on_fixed), [r.message for r in on_fixed]
    on_bug = {r.name: r for r in regress(BUG, [tmp_path])}
    assert not on_bug["diff MOTOR"].passed and "outputs differ at t = 2010 ms" in on_bug["diff MOTOR"].message
    slow = regress(FIXED.replace("T#2s", "T#3s"), [tmp_path])
    assert [r.name for r in slow if not r.passed] == ["reach MOTOR"]


def test_chaos_findings_become_scenarios(tmp_path):
    rep = chaos(TANK, faults=["break:E_STOP@2s", "stuck:START_PB=1@1.5s"], max_seconds=60)
    scns, _ = from_chaos(rep)
    assert scns and all(s["kind"] == "chaos" and s["faults"] for s in scns)
    for s in scns:
        save(s, tmp_path)
    results = regress(TANK, [tmp_path])
    assert results and not any(r.passed for r in results)
    hardened = TANK.replace("PUMP     := Filling AND", "PUMP     := FALSE AND")
    assert all(r.passed for r in regress(hardened, [tmp_path]))


def test_bad_files_and_mismatched_programs(tmp_path):
    (tmp_path / "junk.json").write_text("{not json")
    (tmp_path / "other.json").write_text(json.dumps({"format": "x"}))
    (tmp_path / "kind.json").write_text(json.dumps({"format": FORMAT, "kind": "nope"}))
    res = regress(TANK, [tmp_path])
    assert len(res) == 3 and not any(r.passed for r in res)
    with pytest.raises(RegressionError):
        collect([tmp_path / "missing"])
    with pytest.raises(RegressionError):
        load(tmp_path / "other.json")
    renamed = inputs_scenario("x", "test", "P", [Step({"NOPE": True}, [], {}, 10)], 10)
    p = save(renamed, tmp_path / "s")
    assert "not an input" in regress(TANK, [p])[0].message
    unknown = inputs_scenario("y", "test", "P", [Step({"START_PB": True}, [], {}, 10)], 10, expect=["NOPE"])
    assert "cannot check" in regress(TANK, [save(unknown, tmp_path / "s")])[0].message
    chaos_bad = {"format": FORMAT, "kind": "chaos", "station": "nope"}
    (tmp_path / "s" / "c.json").write_text(json.dumps(chaos_bad))
    assert "unknown station" in regress(TANK, [tmp_path / "s" / "c.json"])[0].message
    ok = inputs_scenario("z", "test", "P", [Step({"START_PB": True}, [], {}, 10)], 10)
    assert regress(TANK, [save(ok, tmp_path / "s")])[0].message == "ran without error"
