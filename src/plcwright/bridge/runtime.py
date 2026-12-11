"""SoftPLC: run a Structured Text program against any :class:`~plcwright.bridge.IOBridge`.

This is PLCwright's interpreter used as a small soft PLC: read inputs, scan, write outputs, at a fixed
scan time, either as fast as possible in lockstep with a simulated machine, or on the wall clock
against a free-running machine (the Gazebo cell, an ESP32, a real I/O island)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..st import ast as A
from ..st.interpreter import Interpreter, STRuntimeError
from ..stations.base import Binding, Station
from .base import IOBridge


@dataclass
class RunStats:
    scans: int = 0
    t_ms: int = 0
    overruns: int = 0  # real-time scans that started late by more than one scan period
    max_scan_ms: float = 0.0  # longest read+execute+write time
    error: str | None = None
    outputs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "scans": self.scans,
            "t_ms": self.t_ms,
            "overruns": self.overruns,
            "max_scan_ms": round(self.max_scan_ms, 3),
            "error": self.error,
            "outputs": self.outputs,
        }


def identity_binding(program: A.Program) -> Binding:
    """Bind every VAR_INPUT / VAR_OUTPUT to the signal of the same name (no station profile)."""
    b = Binding()
    for d in program.decls:
        if d.section in ("VAR_INPUT", "VAR_OUTPUT"):
            b.mapped[d.name] = d.name
    return b


class SoftPLC:
    def __init__(
        self,
        program: A.Program,
        bridge: IOBridge,
        station: Station | None = None,
        scan_ms: int = 10,
        binding: Binding | None = None,
    ):
        if scan_ms <= 0:
            raise ValueError("scan time must be positive")
        self.program = program
        self.bridge = bridge
        self.station = station
        self.scan_ms = scan_ms
        self.binding = binding or (station.bind(program) if station else identity_binding(program))
        self.interp = Interpreter(program)
        self.t_ms = 0
        self.stats = RunStats()
        if station is not None:
            self._outputs = [(s.name, v) for s in station.outputs if (v := self.binding.var(s.name)) is not None]
        else:
            self._outputs = [(d.name, d.name) for d in program.decls if d.section == "VAR_OUTPUT"]

    def scan(self) -> dict[str, Any]:
        """One PLC scan: inputs -> program -> outputs, then let a lockstep machine advance."""
        t0 = time.perf_counter()
        self.binding.write_inputs(self.interp, self.bridge.read_inputs())
        self.interp.scan(self.t_ms)
        outputs = {sig: self.interp.get(var) for sig, var in self._outputs}
        self.bridge.write_outputs(outputs)
        self.bridge.advance(self.scan_ms)
        self.stats.max_scan_ms = max(self.stats.max_scan_ms, (time.perf_counter() - t0) * 1000)
        self.t_ms += self.scan_ms
        self.stats.scans += 1
        self.stats.t_ms = self.t_ms
        self.stats.outputs = outputs
        return outputs

    def run(
        self,
        duration_ms: int | None = None,
        realtime: bool | None = None,
        stop: threading.Event | None = None,
        on_scan: Callable[[SoftPLC, dict[str, Any]], bool | None] | None = None,
    ) -> RunStats:
        """Scan until ``duration_ms`` of PLC time, ``stop`` is set, or ``on_scan`` returns True.

        ``realtime`` defaults to True for free-running bridges and False for lockstep ones."""
        realtime = (not self.bridge.lockstep) if realtime is None else realtime
        period = self.scan_ms / 1000
        next_t = time.monotonic()
        try:
            while duration_ms is None or self.t_ms <= duration_ms:
                if stop is not None and stop.is_set():
                    break
                outputs = self.scan()
                if on_scan is not None and on_scan(self, outputs):
                    break
                if realtime:
                    next_t += period
                    delay = next_t - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                    elif -delay > period:
                        self.stats.overruns += 1
                        next_t = time.monotonic()
        except STRuntimeError as e:
            self.stats.error = f"runtime error at t={self.t_ms} ms: {e}"
        return self.stats
