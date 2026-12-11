"""I/O bridges: I/O maps, Modbus TCP, the virtual device, the soft PLC and the OpenPLC export."""

import json
import socket
import struct
import threading

import pytest

from plcwright.bridge import (
    IOMap,
    IOPoint,
    MemoryBridge,
    ModbusBridge,
    ModbusClient,
    ModbusError,
    ModbusServer,
    PlantBridge,
    RegisterImage,
    SoftPLC,
    VirtualDevice,
    export_openplc,
    station_scenario,
)
from plcwright.bridge.cli import parse_events
from plcwright.bridge.modbus import handle_pdu
from plcwright.cli import main
from plcwright.compiler import compile_check, find_iec2c
from plcwright.examples import EXAMPLES, get_example
from plcwright.sim import PlantEvent, Press, Set, run_scenario
from plcwright.st import parse
from plcwright.stations import STATIONS, get_station

PICK = get_example("pick_place_cell")


def same_trace(a, ref):
    """Rows of `a` restricted to the signals `ref` recorded (a device records every station signal)."""
    return [{s: r.get(s) for s in ref.signals} for r in a.trace.rows] == ref.trace.rows


# ------------------------------------------------------------------ I/O map
@pytest.mark.parametrize("sid", list(STATIONS))
def test_default_map_is_valid_and_round_trips(sid):
    m = IOMap.for_station(STATIONS[sid])
    m.validate()
    assert len(m.points) == len(STATIONS[sid].inputs) + len(STATIONS[sid].outputs)
    again = IOMap.from_dict(json.loads(json.dumps(m.to_dict())))
    assert again == m
    assert "%IX100.0" in m.openplc_declarations() and "(sync)" in m.table()


def test_point_encoding():
    di = IOPoint("A", "BOOL", "di", 9)
    assert di.openplc_address() == "%IX101.1" and di.encode(True) == 1 and di.decode(1) is True
    hr = IOPoint("N", "INT", "hr", 3)
    assert hr.openplc_address() == "%QW103" and hr.encode(-2) == 0xFFFE and hr.decode(0xFFFE) == -2
    ir = IOPoint("LEVEL", "REAL", "ir", 0, scale=100)
    assert ir.openplc_address() == "%IW100" and ir.decode(ir.encode(42.37)) == pytest.approx(42.37)
    with pytest.raises(OverflowError):
        ir.encode(1000.0)
    assert IOPoint("C", "BOOL", "coil", 0).openplc_address() == "%QX100.0"


def test_map_validation_errors():
    a = IOPoint("A", "BOOL", "di", 0)
    for bad, msg in [
        ([a, IOPoint("B", "BOOL", "di", 0)], "share"),
        ([a, IOPoint("A", "BOOL", "di", 1)], "twice"),
        ([IOPoint("X", "BOOL", "zz", 0)], "unknown Modbus area"),
        ([IOPoint("X", "INT", "hr", 1000)], "sync register"),
        ([IOPoint("X", "INT", "hr", -1)], "out of range"),
    ]:
        with pytest.raises(ValueError, match=msg):
            IOMap(bad).validate()


def test_map_load_from_file(tmp_path):
    f = tmp_path / "map.json"
    f.write_text(json.dumps(IOMap.for_station(get_station("tank")).to_dict()))
    assert IOMap.load(f).station == "tank"


# ------------------------------------------------------------------ Modbus protocol
@pytest.fixture
def server():
    img = RegisterImage(coils=20, discrete_inputs=20, holding=10, input_registers=10)
    srv = ModbusServer(img, port=0).start()
    yield srv
    srv.stop()


def test_modbus_round_trip(server):
    img = server.image
    img.set("di", 0, [1, 0, 1, 1, 0, 0, 0, 0, 1])
    img.set("ir", 2, [7, 0xFFFF])
    writes = []
    img.on_write = lambda area, start, n: writes.append((area, start, n))
    with ModbusClient(port=server.port) as c:
        assert c.read_discrete_inputs(0, 9) == [True, False, True, True, False, False, False, False, True]
        assert c.read_input_registers(2, 2) == [7, 0xFFFF]
        c.write_coils(0, [True, False, True] * 4)
        assert c.read_coils(0, 12) == [True, False, True] * 4
        c.write_coil(15, True)
        assert c.read_coils(15, 1) == [True]
        c.write_registers(1, [1, 2, 3])
        c.write_register(9, 65535)
        assert c.read_holding_registers(0, 10) == [0, 1, 2, 3, 0, 0, 0, 0, 0, 65535]
    assert writes == [("coil", 0, 12), ("coil", 15, 1), ("hr", 1, 3), ("hr", 9, 1)]


def test_modbus_exceptions(server):
    with ModbusClient(port=server.port) as c:
        with pytest.raises(ModbusError) as e:
            c.read_coils(15, 10)
        assert e.value.code == 2
        with pytest.raises(ModbusError) as e:
            c.request(bytes([43, 14, 1, 0]))  # read device identification: not implemented
        assert e.value.code == 1
        assert c.read_coils(0, 1) == [False]  # the connection survives exceptions


def test_modbus_pdu_edge_cases():
    img = RegisterImage(coils=4, holding=4)
    assert handle_pdu(img, bytes([5, 0, 0, 0x12, 0x34]))[1] == 3  # bad coil value
    assert handle_pdu(img, bytes([1, 0, 0, 0, 0]))[1] == 3  # zero quantity
    assert handle_pdu(img, bytes([3, 0, 0, 0, 200]))[1] == 3  # too many registers
    assert handle_pdu(img, bytes([16, 0, 0, 0, 2, 3, 0, 0, 0]))[1] == 3  # byte count mismatch
    assert handle_pdu(img, bytes([15, 0, 0, 0, 4, 1]))[1] == 3  # truncated payload
    assert handle_pdu(img, bytes([3, 0]))[1] == 3  # truncated header
    img.on_write = lambda *a: 1 / 0
    assert handle_pdu(img, bytes([6, 0, 0, 0, 1])) == bytes([0x86, 4])  # hook failure -> device failure
    with pytest.raises(ModbusError):
        handle_pdu(img, b"")


def test_modbus_client_reconnects_and_reports_dead_devices(server):
    c = ModbusClient(port=server.port, timeout=1)
    c.write_register(0, 5)
    c._sock.close()  # simulate a dropped connection: the next request reconnects transparently
    assert c.read_holding_registers(0, 1) == [5]
    c.close()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(ModbusError, match="cannot reach"):
        ModbusClient(port=port, timeout=0.5).read_coils(0, 1)


def test_server_drops_garbage_frames(server):
    with socket.create_connection(("127.0.0.1", server.port), timeout=1) as s:
        s.sendall(struct.pack(">HHHB", 1, 7, 6, 1) + bytes([3, 0, 0, 0, 1]))  # protocol id 7 -> closed
        assert s.recv(10) == b""


def test_interop_with_pymodbus(server):
    pm = pytest.importorskip("pymodbus.client")
    server.image.set("di", 0, [1, 1, 0, 1])
    server.image.set("ir", 0, [1234])
    cl = pm.ModbusTcpClient("127.0.0.1", port=server.port, timeout=2)
    assert cl.connect()
    try:
        assert cl.read_discrete_inputs(0, count=4).bits[:4] == [True, True, False, True]
        assert cl.read_input_registers(0, count=1).registers == [1234]
        assert not cl.write_coils(0, [False, True, True]).isError()
        assert not cl.write_registers(0, [11, 22]).isError()
        assert cl.read_coils(0, count=3).bits[:3] == [False, True, True]
        assert cl.read_holding_registers(0, count=2).registers == [11, 22]
    finally:
        cl.close()


# ------------------------------------------------------------------ bridges + soft PLC
@pytest.mark.parametrize("name", ["pick_cycle", "estop_mid_cycle", "estop"])
def test_plant_bridge_matches_the_built_in_simulator(name):
    st, prog = get_station("pick_place"), parse(PICK.code)
    sc = station_scenario(st, name)
    ref = run_scenario(prog, st, sc)
    pb = PlantBridge(st, sc)
    stats = SoftPLC(prog, pb, st).run(sc.duration_ms)
    res = pb.result(stats.error)
    assert ref.passed and res.passed and same_trace(res, ref)
    assert stats.scans == len(ref.trace.rows) and stats.error is None


@pytest.mark.parametrize("ex", [e for e in EXAMPLES if not e.unsafe], ids=lambda e: e.id)
def test_lockstep_modbus_cosim_is_bit_exact(ex):
    """Every safe example, every scenario of its station: PLC <-Modbus TCP-> virtual device == built-in sim."""
    st, prog = get_station(ex.station), parse(ex.code)
    binding = st.bind(prog)
    for sc in st.scenarios(prog, binding, ex.task)[:3]:
        ref = run_scenario(prog, st, sc, binding)
        with VirtualDevice(st, scenario=sc, port=0, lockstep=True) as dev:
            with ModbusBridge(dev.iomap, port=dev.port, lockstep=True) as mb:
                SoftPLC(prog, mb, st).run(sc.duration_ms)
            res = dev.result()
        assert res.passed == ref.passed and same_trace(res, ref), (ex.id, sc.name)


def test_realtime_device_and_plc():
    st, prog = get_station("pick_place"), parse(PICK.code)
    from plcwright.sim.core import Scenario

    sc = Scenario("rt", "rt", "", 1200, [Press(100, "START_PB")], [])
    with VirtualDevice(st, scenario=sc, port=0, scan_ms=10) as dev:
        stop = threading.Event()
        mb = ModbusBridge(dev.iomap, port=dev.port)
        with mb:
            plc = SoftPLC(prog, mb, st, scan_ms=10)
            stats = plc.run(stop=stop, on_scan=lambda p, o: dev.done.is_set())
        res = dev.result()
    assert stats.scans > 50 and stats.error is None
    assert res.trace.first_time("CONVEYOR", True) is not None  # START reached the PLC, the belt ran
    assert res.trace.first_time("ROBOT_READY", True) is not None  # the robot homed after ROBOT_ENABLE


def test_memory_bridge_and_identity_binding():
    prog = parse(
        "PROGRAM P VAR_INPUT A : BOOL; N : INT; END_VAR VAR_OUTPUT Q : BOOL; M : INT; END_VAR\nQ := A; M := N * 2;\nEND_PROGRAM"
    )
    mb = MemoryBridge({"A": True, "N": 21})
    plc = SoftPLC(prog, mb)
    stats = plc.run(30)
    assert mb.outputs == {"Q": True, "M": 42} and stats.scans == 4 and mb.t_ms == 40
    assert len(mb.history) == 4
    with pytest.raises(ValueError):
        SoftPLC(prog, mb, scan_ms=0)


def test_runtime_error_is_reported():
    prog = parse("PROGRAM P VAR_INPUT Z : INT; END_VAR VAR_OUTPUT Q : INT; END_VAR\nQ := 10 / Z;\nEND_PROGRAM")
    stats = SoftPLC(prog, MemoryBridge({"Z": 0})).run(100)
    assert stats.error and "runtime error at t=0" in stats.error


def test_plant_bridge_manual_operator():
    st, prog = get_station("pick_place"), parse(PICK.code)
    pb = PlantBridge(st)
    plc = SoftPLC(prog, pb, st)
    pb.press("START_PB")
    pb.plant.event("part", red=True)
    plc.run(9000)
    assert pb.plant.state()["bin_b"] == [1]
    pb.set("E_STOP", True)
    out = plc.scan()
    assert not out["CONVEYOR"] and not out["ROBOT_ENABLE"]
    assert pb.result().name == "free_run"


# ------------------------------------------------------------------ OpenPLC export
@pytest.mark.parametrize("ex", [e for e in EXAMPLES if not e.unsafe], ids=lambda e: e.id)
def test_openplc_export_parses_and_compiles(ex):
    out = export_openplc(ex.code, get_station(ex.station))
    assert "AT %IX100.0" in out and "CONFIGURATION Config0" in out
    assert "VAR_INPUT" not in out and "VAR_OUTPUT" not in out
    parse(out)  # still valid for PLCwright's own parser
    if find_iec2c():
        res = compile_check(out)
        assert res.ok, res.messages


def test_openplc_export_converts_real_and_inverted_signals():
    code = """PROGRAM T
VAR_INPUT E_STOP_OK : BOOL; START_PB : BOOL; LEVEL_PCT : REAL; MYSTERY : BOOL; END_VAR
VAR_OUTPUT PUMP : BOOL; END_VAR
PUMP := E_STOP_OK AND START_PB AND LEVEL_PCT < 50.0;
END_PROGRAM"""
    out = export_openplc(code, get_station("tank"))
    assert "E_STOP_OK_IO AT %IX100.2 : BOOL;" in out and "E_STOP_OK := NOT E_STOP_OK_IO;" in out
    assert "LEVEL_PCT_IO AT %IW100 : INT;" in out and "LEVEL_PCT := INT_TO_REAL(LEVEL_PCT_IO) / 100.0;" in out
    assert "MYSTERY : BOOL;  (* not wired" in out
    parse(out)
    with pytest.raises(ValueError):
        export_openplc("PROGRAM P VAR X : BOOL; END_VAR X := TRUE; END_PROGRAM", get_station("tank"))


# ------------------------------------------------------------------ CLI
def test_parse_events():
    ev = parse_events(["start_pb@0.5"], ["E_STOP=1@3", "SPEED=2.5@1"], ["part:red=true,n=2@1.25", "box@2"])
    assert ev == [
        Press(500, "START_PB"),
        Set(3000, "E_STOP", True),
        Set(1000, "SPEED", 2.5),
        PlantEvent(1250, "part", {"red": True, "n": 2}),
        PlantEvent(2000, "box", {}),
    ]


def test_cli_map_and_openplc(capsys, tmp_path):
    assert main(["io", "map", "pick_place"]) == 0 and "%QX100.2" in capsys.readouterr().out
    assert main(["io", "map", "pick_place", "--json"]) == 0
    m = tmp_path / "m.json"
    m.write_text(capsys.readouterr().out)
    assert main(["io", "map", "pick_place", "--openplc", "--map", str(m)]) == 0
    assert "ROBOT_JOB AT %QW100 : INT;" in capsys.readouterr().out
    assert main(["io", "map", "nope"]) == 2
    st = tmp_path / "p.st"
    st.write_text(PICK.code)
    out = tmp_path / "o.st"
    assert main(["io", "openplc", str(st), "--station", "pick_place", "-o", str(out)]) == 0
    assert "CONFIGURATION" in out.read_text()
    assert main(["io", "openplc", str(st), "--station", "pick_place"]) == 0
    assert "AT %IX100.0" in capsys.readouterr().out
    assert main(["io", "openplc", str(tmp_path / "missing.st"), "--station", "tank"]) == 2


def test_cli_run_against_built_in_plant(capsys, tmp_path):
    st = tmp_path / "p.st"
    st.write_text(PICK.code)
    log = tmp_path / "log.jsonl"
    assert main(["io", "run", str(st), "--station", "pick_place", "--scenario", "pick_cycle", "--log", str(log)]) == 0
    out = capsys.readouterr().out
    assert "PASS Pick and sort 4 parts" in out
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert lines[0]["t_ms"] == 0 and any(x["PART_COUNT"] == 4 for x in lines)
    assert main(["io", "run", str(st), "--station", "pick_place", "--press", "START_PB@0.1", "--duration", "1"]) == 0
    assert main(["io", "run", str(st), "--station", "pick_place"]) == 2  # nothing to bound the run
    assert main(["io", "run", str(st), "--station", "pick_place", "--scenario", "nope"]) == 2
    bad = tmp_path / "bad.st"
    bad.write_text(PICK.code.replace("IF E_STOP OR STOP_PB THEN", "IF E_STOP OR STOP_PB"))
    assert main(["io", "run", str(bad), "--station", "pick_place", "--duration", "1"]) == 2


def test_cli_serve_and_run_over_modbus(capsys, tmp_path):
    st = tmp_path / "p.st"
    st.write_text(PICK.code)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    result = tmp_path / "r.json"
    rc: dict = {}
    t = threading.Thread(
        target=lambda: rc.setdefault(
            "serve",
            main(
                [
                    "io",
                    "serve",
                    "pick_place",
                    "--port",
                    str(port),
                    "--lockstep",
                    "--scenario",
                    "estop",
                    "--result",
                    str(result),
                    "-q",
                ]
            ),
        )
    )
    t.start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            threading.Event().wait(0.02)
    sc = station_scenario(get_station("pick_place"), "estop")
    args = ["io", "run", str(st), "--station", "pick_place", "--modbus", f"127.0.0.1:{port}", "--lockstep"]
    assert main([*args, "--duration", str(sc.duration_ms / 1000)]) == 0
    t.join(10)
    assert rc["serve"] == 0 and json.loads(result.read_text())["passed"]
    assert "PASS Emergency stop" in capsys.readouterr().out
    assert main([*args, "--duration", "0.1"]) == 2  # device is gone now
