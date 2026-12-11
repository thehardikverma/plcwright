"""A virtual Modbus TCP I/O device backed by a station's simulated plant.

``plcwright io serve`` runs one of these: the machine (plant + operator panel + optional test
scenario) sits behind a Modbus TCP server, and any PLC can drive it: PLCwright's soft PLC, OpenPLC
configured with a "slave device", or your own controller. It is the same contract the ROS 2 / Gazebo
cell exposes, so a program commissioned here runs unchanged against the 3D digital twin.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from ..sim.core import Scenario, ScenarioResult
from ..sim.player import ScenarioPlayer
from ..st import parse
from ..stations.base import Plant, Station
from .iomap import IOMap
from .modbus import ModbusServer, RegisterImage


def full_binding_program(station: Station):
    """A stub program that declares every station signal, to build the station's full scenario set
    on the machine side (where the real PLC program is unknown)."""
    return parse(f"PROGRAM Device\n{station.io_table()}\nEND_PROGRAM\n")


def station_scenario(station: Station, name: str, task: str = "") -> Scenario:
    prog = full_binding_program(station)
    scs = station.scenarios(prog, station.bind(prog), task)
    for sc in scs:
        if sc.name == name:
            return sc
    raise ValueError(f"station '{station.id}' has no scenario '{name}'. Available: {', '.join(s.name for s in scs)}")


class VirtualDevice:
    """Plant + register image + Modbus server.

    * ``lockstep=True``: the plant advances one scan each time the client writes the sync register
      (see :class:`~plcwright.bridge.modbus.ModbusBridge`), which makes TCP co-simulation reproducible.
    * ``lockstep=False``: the plant runs on the wall clock in a background thread, like real hardware.
    """

    def __init__(
        self,
        station: Station,
        iomap: IOMap | None = None,
        scenario: Scenario | None = None,
        host: str = "127.0.0.1",
        port: int = 5020,
        scan_ms: int = 10,
        lockstep: bool = False,
        plant: Plant | None = None,
        **plant_init: Any,
    ):
        self.station = station
        self.iomap = iomap or IOMap.for_station(station)
        self.iomap.validate()
        self.player = ScenarioPlayer(station, scenario, plant=plant, scan_ms=scan_ms, **plant_init)
        self.image = RegisterImage.for_map(self.iomap)
        self.image.on_write = self._on_write
        self.lockstep = lockstep
        self.scan_ms = scan_ms
        self.server = ModbusServer(self.image, host, port)
        self.done = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._inputs: dict[str, Any] = {}
        self._last_sync: int | None = None
        self._driven: set[tuple[str, int]] = set()
        with self.image.lock:
            self._publish_inputs()

    @property
    def port(self) -> int:
        return self.server.port

    @property
    def plc_connected(self) -> bool:
        """True once a PLC has written the output image at least once."""
        return bool(self._driven)

    # -- image <-> plant ---------------------------------------------------------------
    def _publish_inputs(self) -> None:
        self._inputs = self.player.inputs()
        for p in self.iomap.inputs:
            if p.signal in self._inputs:
                self.image.tables[p.area][p.index] = p.encode(self._inputs[p.signal])

    def outputs(self) -> dict[str, Any]:
        """Output image as the plant sees it. Outputs no client has ever written are left out, so the
        plant applies its own default for them (an unwired output), like the built-in simulator."""
        with self.image.lock:
            return {
                p.signal: p.decode(self.image.tables[p.area][p.index])
                for p in self.iomap.outputs
                if (p.area, p.index) in self._driven
            }

    def tick(self) -> None:
        """Advance the machine by one scan using the outputs currently in the image."""
        with self.image.lock:
            if self.done.is_set():
                return
            self.player.step(self._inputs, self.outputs(), self.scan_ms)
            if self.player.finished:
                self.done.set()
                return
            self._publish_inputs()

    def _on_write(self, area: str, start: int, count: int) -> None:
        self._driven.update((area, i) for i in range(start, start + count))
        sync = self.iomap.sync_register
        if self.lockstep and area == "hr" and start <= sync < start + count:
            value = self.image.tables["hr"][sync]
            if value != self._last_sync:
                self._last_sync = value
                self.tick()

    # -- lifecycle ------------------------------------------------------------------
    def start(self, clock: bool = True) -> VirtualDevice:
        """Start serving. ``clock=False`` leaves the ticking to the caller (e.g. a ROS 2 timer on sim
        time) instead of the internal wall-clock thread."""
        self.server.start()
        if clock and not self.lockstep:
            self._thread = threading.Thread(target=self._run, name="virtual-device", daemon=True)
            self._thread.start()
        return self

    def _run(self) -> None:
        period = self.scan_ms / 1000
        nxt = time.monotonic()
        while not self._stop.is_set() and not self.done.is_set():
            nxt += period
            self.tick()
            delay = nxt - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)
            else:
                nxt = time.monotonic()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self.server.stop()

    def result(self) -> ScenarioResult:
        with self.image.lock:
            return self.player.result()

    def __enter__(self) -> VirtualDevice:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
