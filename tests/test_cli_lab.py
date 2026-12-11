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
    assert "REACH" in out and "scan  1" in out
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
