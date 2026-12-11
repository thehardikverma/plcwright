"""``plcwright io ...``: I/O maps, virtual Modbus devices, the soft PLC and the OpenPLC export."""

from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path
from typing import Any

from ..sim.core import Event, PlantEvent, Press, Scenario, ScenarioResult, Set
from ..st import STSyntaxError, parse
from ..stations import STATIONS, get_station
from .base import IOBridge, PlantBridge
from .device import VirtualDevice, station_scenario
from .iomap import IOMap
from .modbus import ModbusBridge, ModbusError
from .openplc import export_openplc
from .runtime import SoftPLC


def _err(msg: str) -> int:
    print(f"error: {msg}", file=sys.stderr)
    return 2


def _iomap(args) -> IOMap:
    st = get_station(args.station)
    return IOMap.load(args.map) if getattr(args, "map", None) else IOMap.for_station(st)


def _value(text: str) -> Any:
    low = text.lower()
    if low in ("true", "on", "1"):
        return True
    if low in ("false", "off", "0"):
        return False
    try:
        return float(text) if "." in text else int(text)
    except ValueError:
        return text


def parse_events(presses: list[str], sets: list[str], plant: list[str]) -> list[Event]:
    """``START_PB@0.5``, ``E_STOP=1@3``, ``part:red=true@4.5`` (times in seconds)."""
    out: list[Event] = []
    for spec in presses:
        sig, _, at = spec.partition("@")
        out.append(Press(int(float(at or 0) * 1000), sig.upper()))
    for spec in sets:
        lhs, _, at = spec.partition("@")
        sig, _, val = lhs.partition("=")
        out.append(Set(int(float(at or 0) * 1000), sig.upper(), _value(val or "1")))
    for spec in plant:
        lhs, _, at = spec.partition("@")
        name, _, kv = lhs.partition(":")
        params = dict(p.split("=", 1) for p in kv.split(",") if "=" in p)
        out.append(PlantEvent(int(float(at or 0) * 1000), name, {k: _value(v) for k, v in params.items()}))
    return out


def _scenario(args, station) -> Scenario | None:
    events = parse_events(args.press or [], args.set or [], args.event or [])
    duration = int(args.duration * 1000) if args.duration else None
    if args.scenario:
        sc = station_scenario(station, args.scenario)
        if events:
            sc.events = list(sc.events) + events
        return sc
    if events or duration:
        return Scenario("manual", "Manual run", "events from the command line", duration or 10**9, events, [])
    return None


def print_scenario_result(r: ScenarioResult) -> None:
    print(f"{'PASS' if r.passed else 'FAIL'} {r.title}")
    if r.error:
        print(f"     error: {r.error}")
    for c in r.checks:
        print(f"     {'ok  ' if c.passed else 'FAIL'} {c.name} - {c.detail}")


# ------------------------------------------------------------------ commands
def cmd_io_map(args) -> int:
    try:
        m = _iomap(args)
    except (ValueError, OSError) as e:
        return _err(str(e))
    if args.json:
        print(json.dumps(m.to_dict(), indent=2))
    elif args.openplc:
        print(m.openplc_declarations())
    else:
        print(m.table())
    return 0


def cmd_io_serve(args) -> int:
    try:
        st = get_station(args.station)
        m = _iomap(args)
        sc = _scenario(args, st)
        dev = VirtualDevice(st, m, sc, args.host, args.port, args.scan_ms, lockstep=args.lockstep)
    except (ValueError, OSError) as e:
        return _err(str(e))
    mode = "lockstep (advances on each sync-register write)" if args.lockstep else f"real time, {args.scan_ms} ms"
    print(f"virtual {st.title} on modbus://{args.host}:{dev.port}  [{mode}]", flush=True)
    if not args.quiet:
        print(m.table(), flush=True)
    dev.start()
    try:
        while not dev.done.wait(0.2):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        dev.stop()
    res = dev.result()
    if sc is not None and sc.checks:
        print_scenario_result(res)
    if args.result:
        Path(args.result).write_text(json.dumps(res.to_dict(include_series=False), indent=2, default=str))
    return 0 if res.passed else 1


def cmd_io_run(args) -> int:
    path = Path(args.file)
    if not path.is_file():
        return _err(f"{path} not found")
    try:
        program = parse(path.read_text(encoding="utf-8"))
        st = get_station(args.station)
    except (STSyntaxError, ValueError) as e:
        return _err(str(e))
    duration = int(args.duration * 1000) if args.duration else None
    bridge: IOBridge
    plant_bridge: PlantBridge | None = None
    try:
        if args.modbus:
            host, _, port = args.modbus.rpartition(":")
            bridge = ModbusBridge(_iomap(args), host or "127.0.0.1", int(port), lockstep=args.lockstep)
        else:
            sc = _scenario(args, st)
            plant_bridge = bridge = PlantBridge(st, sc, scan_ms=args.scan_ms)
            if duration is None and sc is not None:
                duration = sc.duration_ms
    except (ValueError, OSError) as e:
        return _err(str(e))
    if duration is None and not args.modbus:
        return _err("give --duration or --scenario for a simulated run")
    log = open(args.log, "w", encoding="utf-8") if args.log else None  # noqa: SIM115 - closed below
    last: dict[str, Any] = {}

    def on_scan(plc: SoftPLC, outputs: dict) -> None:
        nonlocal last
        if log is not None and outputs != last:
            log.write(json.dumps({"t_ms": plc.t_ms - plc.scan_ms, **outputs}) + "\n")
        last = outputs

    stop = threading.Event()
    try:
        with bridge:
            plc = SoftPLC(program, bridge, st, args.scan_ms)
            where = f"modbus://{args.modbus}" if args.modbus else "built-in plant"
            print(f"soft PLC: {program.name} -> {where}, scan {args.scan_ms} ms", flush=True)
            stats = plc.run(
                duration, realtime=None if args.realtime is None else args.realtime, stop=stop, on_scan=on_scan
            )
    except KeyboardInterrupt:
        stop.set()
        stats = plc.stats
    except ModbusError as e:
        return _err(str(e))
    finally:
        if log is not None:
            log.close()
    print(json.dumps(stats.to_dict()))
    if plant_bridge is not None and plant_bridge.player.scenario is not None and plant_bridge.player.scenario.checks:
        res = plant_bridge.result(stats.error)
        print_scenario_result(res)
        return 0 if res.passed else 1
    return 1 if stats.error else 0


def cmd_io_openplc(args) -> int:
    path = Path(args.file)
    if not path.is_file():
        return _err(f"{path} not found")
    try:
        out = export_openplc(path.read_text(encoding="utf-8"), get_station(args.station), _iomap(args))
    except (STSyntaxError, ValueError, OSError) as e:
        return _err(str(e))
    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
        print(f"saved OpenPLC program to {args.output}")
    else:
        print(out, end="")
    return 0


def add_io_parser(sub: argparse._SubParsersAction) -> None:
    io = sub.add_parser("io", help="I/O bridges: Modbus maps, virtual devices, soft PLC, OpenPLC export")
    iosub = io.add_subparsers(dest="io_cmd", required=True)
    stations = ", ".join(STATIONS)

    def station_arg(sp, positional=True):
        if positional:
            sp.add_argument("station", help=f"station: {stations}")
        else:
            sp.add_argument("--station", required=True, help=f"station: {stations}")
        sp.add_argument("--map", metavar="FILE", help="custom I/O map (JSON from 'plcwright io map --json')")

    def events_args(sp):
        sp.add_argument("--scenario", help="play one of the station's test scenarios (and check it)")
        sp.add_argument("--press", action="append", metavar="SIG@S", help="press a button, e.g. START_PB@0.5")
        sp.add_argument("--set", action="append", metavar="SIG=V@S", help="set an input, e.g. E_STOP=1@3")
        sp.add_argument("--event", action="append", metavar="NAME[:K=V]@S", help="plant event, e.g. part:red=true@1")
        sp.add_argument("--duration", type=float, help="stop after this many seconds of machine time")
        sp.add_argument("--scan-ms", type=int, default=10, help="scan / tick time in ms (default 10)")

    mp = iosub.add_parser("map", help="show a station's Modbus / OpenPLC I/O map")
    station_arg(mp)
    g = mp.add_mutually_exclusive_group()
    g.add_argument("--json", action="store_true", help="JSON (edit it and pass it back with --map)")
    g.add_argument("--openplc", action="store_true", help="located VAR declarations for OpenPLC")
    mp.set_defaults(func=cmd_io_map)

    sv = iosub.add_parser("serve", help="serve a simulated station as a Modbus TCP I/O device")
    station_arg(sv)
    sv.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    sv.add_argument("--port", type=int, default=5020, help="TCP port (default 5020; 0 = any free port)")
    sv.add_argument("--lockstep", action="store_true", help="advance only when the PLC writes the sync register")
    sv.add_argument("--result", metavar="FILE", help="write the scenario result as JSON")
    sv.add_argument("-q", "--quiet", action="store_true", help="don't print the I/O map")
    events_args(sv)
    sv.set_defaults(func=cmd_io_serve)

    rn = iosub.add_parser("run", help="run a .st program as a soft PLC against a device or the built-in plant")
    rn.add_argument("file")
    station_arg(rn, positional=False)
    rn.add_argument("--modbus", metavar="HOST:PORT", help="Modbus TCP I/O device (default: built-in plant)")
    rn.add_argument("--lockstep", action="store_true", help="drive a PLCwright virtual device in lockstep")
    rn.add_argument("--realtime", action=argparse.BooleanOptionalAction, default=None, help="pace scans on the clock")
    rn.add_argument("--log", metavar="FILE", help="write output changes as JSON lines")
    events_args(rn)
    rn.set_defaults(func=cmd_io_run)

    op = iosub.add_parser("openplc", help="export a program for OpenPLC with I/O wired to a Modbus device")
    op.add_argument("file")
    station_arg(op, positional=False)
    op.add_argument("-o", "--output", help="write to this file instead of stdout")
    op.set_defaults(func=cmd_io_openplc)
