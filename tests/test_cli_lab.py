"""CLI commands prove / verify / chaos / mcp."""

import io
import json
import sys
from pathlib import Path

from plcwright.cli import main
from plcwright.cli_lab import load_code

LAB = Path(__file__).parent.parent / "docs" / "lab"


def test_prove_cli(capsys, tmp_path):
    assert main(["prove", "star_delta"]) == 0
    out = capsys.readouterr().out
    assert "PROVED" in out and "complete - results are proofs" in out and "all properties hold" in out
    assert main(["verify", str(LAB / "sorter_restart_bug.st")]) == 1
    out = capsys.readouterr().out
    assert "VIOLATED" in out and "timed replay reproduces it" in out and "PAUSETMR (TON) time elapsed" in out
    assert main(["prove", "unsafe_conveyor"]) == 1
    assert "stopped early" in capsys.readouterr().out
    assert main(["prove", "batch_counter", "--max-depth", "10"]) == 0
    assert "bounded" in capsys.readouterr().out


def test_prove_cli_options(capsys):
    args = ["prove", "motor_start_stop", "--station", "none", "--prop", "E_STOP -> NOT MOTOR"]
    args += ["--spec", "MOTOR may only run after START_PB", "--reach", "MOTOR", "--witness", "--fix", "STOP_PB=0"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "REACH" in out and "scan   1" in out
    assert main(["prove", "motor_start_stop", "--json", "--reach", "RUN_LAMP"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["ok"] and d["complete"] and d["reach"][0]["reachable"]
    assert main(["prove", "conveyor_sorting", "--domain", "BOX_SENSOR=0", "--assume", "TALL_SENSOR -> BOX_SENSOR"]) == 0
    capsys.readouterr()
    assert main(["prove", "missing.st"]) == 2
    assert main(["prove", "motor_start_stop", "--prop", "NOPE"]) == 2
    assert main(["prove", "motor_start_stop", "--fix", "X"]) == 2
    err = capsys.readouterr().err
    assert "neither a file" in err and "undeclared" in err and "NAME=VALUE" in err


def test_prove_dead_output(capsys, tmp_path):
    f = tmp_path / "d.st"
    f.write_text(
        "PROGRAM D\nVAR_INPUT START_PB : BOOL; STOP_PB : BOOL; E_STOP : BOOL; END_VAR\n"
        "VAR_OUTPUT MOTOR : BOOL; FAULT_LAMP : BOOL; END_VAR\n"
        "MOTOR := (START_PB OR MOTOR) AND NOT STOP_PB AND NOT E_STOP;\nFAULT_LAMP := FALSE;\nEND_PROGRAM\n"
    )
    assert main(["prove", str(f)]) == 0
    assert "dead output" in capsys.readouterr().out


def test_chaos_cli(capsys):
    assert main(["chaos", "motor_start_stop", "--fuzz", "3", "--seed", "2"]) == 0
    out = capsys.readouterr().out
    assert "safety score 100%" in out and "random multi-fault" in out and "fix:" in out
    args = ["chaos", str(LAB / "tank_no_hh.st"), "--scenario", "level_control", "--fault", "stuck:LEVEL_HIGH=0"]
    assert main(args) == 1
    out = capsys.readouterr().out
    assert "ERROR" in out and "overflowed" in out
    assert main(["chaos", "unsafe_conveyor", "--fault", "jitter=20ms", "--scenario", "estop"]) == 1
    assert "WITHOUT faults" in capsys.readouterr().out
    assert main(["chaos", "motor_start_stop", "--json", "--fault", "blip@1s+50ms"]) == 0
    assert json.loads(capsys.readouterr().out)["score"] == 100.0
    assert main(["chaos", "motor_start_stop", "--fault", "bogus"]) == 2


def test_mcp_cli(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\n'))
    assert main(["mcp"]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == {}


def test_load_code(tmp_path):
    f = tmp_path / "x.st"
    f.write_text("PROGRAM X END_PROGRAM")
    assert load_code(str(f)).startswith("PROGRAM X") and "PROGRAM" in load_code("tank_level")


# ---------------------------------------------------------------- round 2: diff-prove, why, regress, timed specs
def test_diff_prove_cli(capsys, tmp_path):
    bug, fixed = str(LAB / "sorter_restart_bug.st"), str(LAB / "sorter_fixed.st")
    assert main(["diff-prove", bug, fixed, "--save-scenario", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "DIFFERS" in out and "MOTOR: old = True, new = False after 3 scan(s)" in out and "t = 2010 ms" in out
    assert "saved regression scenario" in out and len(list(tmp_path.glob("*.json"))) == 2
    assert main(["equiv", fixed, fixed]) == 0
    assert "EQUIVALENT" in capsys.readouterr().out
    slow = tmp_path / "slow.st"
    slow.write_text((LAB / "sorter_fixed.st").read_text().replace("T#2s", "T#3s"))
    assert main(["diff-prove", fixed, str(slow), "--ignore", "RUN_LAMP"]) == 1
    out = capsys.readouterr().out
    assert "preset changed" in out and "scans 2-20 (19x)" in out and "ignored  : RUN_LAMP" in out
    assert main(["diff-prove", fixed, str(slow), "--abstract", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "equivalent"
    assert (
        main(["diff-prove", bug, fixed, "--allow", "OLD.RUNNING <> NEW.RUNNING", "--allow", "OLD.PAUSED <> NEW.PAUSED"])
        == 0
    )
    assert "may differ when" in capsys.readouterr().out
    assert main(["diff-prove", bug, fixed, "--max-depth", "1"]) == 0
    assert "within the search bound" in capsys.readouterr().out
    assert main(["diff-prove", bug, "missing.st"]) == 2


def test_why_cli(capsys, tmp_path):
    assert main(["why", "tank_level", "PUMP"]) == 0
    assert "PUMP can turn ON" in capsys.readouterr().out
    assert main(["why", "tank_level", "PUMP", "--state", "HHLATCH=1", "--fix", "RESET_PB=0"]) == 1
    out = capsys.readouterr().out
    assert "can NEVER turn ON" in out and "line  43: HHLATCH is always TRUE" in out and "RESET_PB is never TRUE" in out
    assert main(["why", "tank_level", "PUMP AND LEVEL_HIGH"]) == 1
    assert "exclude each other" in capsys.readouterr().out
    fixed = str(LAB / "sorter_fixed.st")
    assert (
        main(
            [
                "why-not",
                fixed,
                "MOTOR",
                "--state",
                "PAUSED=1",
                "--fix",
                "BOX_SENSOR=1",
                "--save-scenario",
                str(tmp_path),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "at t = 2.01 s" in out and "saved regression scenario" in out
    assert main(["why", "tank_level", "ALARM AND NOT LEVEL_HH", "--max-depth", "1", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["verdict"] == "unknown"
    assert main(["why", "tank_level", "PUMP", "--fix", "LEVEL_HH=1", "--save-scenario", str(tmp_path)]) == 1
    assert "nothing to save" in capsys.readouterr().out
    assert main(["why", "tank_level", "NOPE"]) == 2


def test_prove_timed_specs_and_regress_cli(capsys, tmp_path):
    spec = "after START_PB, MOTOR is on within 100 ms"
    assert main(["prove", "motor_start_stop", "--station", "none", "--spec", spec]) == 1
    out = capsys.readouterr().out
    assert "exact timing" in out and "RESPONDS(START_PB, MOTOR, 100)" in out
    assert (
        main(["prove", "tank_level", "--state", "HHLATCH=1", "--fix", "RESET_PB=0", "--exact", "--scan-ms", "50"]) == 0
    )
    out = capsys.readouterr().out
    assert "starting : HHLATCH" in out and "exact, 50 ms scan" not in out  # tank has no timers
    bug, fixed = str(LAB / "sorter_restart_bug.st"), str(LAB / "sorter_fixed.st")
    assert main(["prove", bug, "--save-scenario", str(tmp_path)]) == 1
    capsys.readouterr()
    assert main(["prove", bug, "--json", "--save-scenario", str(tmp_path / "j")]) == 1
    capsys.readouterr()
    assert len(list((tmp_path / "j").glob("*.json"))) == 1
    assert main(["regress", bug, str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "1 of 1 scenario(s) failed" in out
    assert main(["regress", fixed, str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["passed"]
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["regress", fixed, str(empty)]) == 2
    assert main(["regress", fixed, str(tmp_path / "missing")]) == 2


def test_chaos_save_scenario_cli(capsys, tmp_path):
    args = ["chaos", "tank_level", "--fault", "break:E_STOP@2s", "--save-scenario", str(tmp_path)]
    assert main(args) == 0  # warnings only
    assert "saved regression scenario" in capsys.readouterr().out
    assert main(["regress", "tank_level", str(tmp_path)]) == 1
    assert "[chaos]" in capsys.readouterr().out
