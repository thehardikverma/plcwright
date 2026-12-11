"""Scenario playback on the *machine* side.

:func:`plcwright.sim.run_scenario` owns the whole loop (plant + interpreter). When the PLC lives
somewhere else (a Modbus device being polled by PLCwright's soft PLC, by OpenPLC or by real hardware
logic), the machine side has to play the scenario on its own: apply operator and plant events at the
right time, record the trace and evaluate the checks. :class:`ScenarioPlayer` does exactly that, with
the same event semantics as ``run_scenario`` (the tests prove both give identical traces).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from .core import CheckResult, PlantEvent, Press, Scenario, ScenarioResult, Set, Trace

if TYPE_CHECKING:  # pragma: no cover
    from ..stations.base import Plant, Station


class ScenarioPlayer:
    def __init__(
        self,
        station: Station,
        scenario: Scenario | None = None,
        plant: Plant | None = None,
        scan_ms: int = 10,
        record: bool = True,
        **plant_init: Any,
    ):
        self.station = station
        self.scenario = scenario
        self.scan_ms = scan_ms
        self.plant = plant or station.make_plant()
        self.plant.reset(**{**(scenario.plant_init if scenario else {}), **plant_init})
        self.operator: dict[str, Any] = {s.name: s.default for s in station.inputs if s.operator}
        self.trace = Trace(scan_ms)
        self.record = record
        self.signals = [s.name for s in station.inputs + station.outputs]
        self.t_ms = 0
        self._events = sorted(scenario.events, key=lambda e: e.at_ms) if scenario else []
        self._ei = 0
        self._releases: list[tuple[int, str]] = []
        self.outputs: dict[str, Any] = {}

    # -- operator (HMI) --------------------------------------------------------------
    def press(self, signal: str, duration_ms: int = 200) -> None:
        self.operator[signal] = True
        self._releases.append((self.t_ms + duration_ms, signal))
        self.trace.notes.append((self.t_ms, f"operator presses {signal}"))

    def set(self, signal: str, value: Any) -> None:
        self.operator[signal] = value
        self.trace.notes.append((self.t_ms, f"operator sets {signal} = {value}"))

    def plant_event(self, name: str, **args: Any) -> str:
        note = self.plant.event(name, **args) or name
        self.trace.notes.append((self.t_ms, note))
        return note

    # -- scan cycle ------------------------------------------------------------------
    def inputs(self) -> dict[str, Any]:
        """Apply everything due at the current time and return the input image (sensors + operator)."""
        t = self.t_ms
        while self._ei < len(self._events) and self._events[self._ei].at_ms <= t:
            ev = self._events[self._ei]
            self._ei += 1
            if isinstance(ev, Press):
                self.press(ev.signal, ev.duration_ms)
            elif isinstance(ev, Set):
                self.set(ev.signal, ev.value)
            elif isinstance(ev, PlantEvent):
                self.plant_event(ev.name, **ev.args)
        for due, sig in [r for r in self._releases if r[0] <= t]:
            self.operator[sig] = False
            self._releases.remove((due, sig))
        return {**self.plant.sensors(), **self.operator}

    def step(self, inputs: Mapping[str, Any], outputs: Mapping[str, Any], dt_ms: int | None = None) -> None:
        """Record this scan (inputs seen by the PLC + outputs it produced) and move the plant on."""
        dt = self.scan_ms if dt_ms is None else dt_ms
        self.outputs = dict(outputs)
        if self.record:
            row = {**inputs, **outputs}
            self.trace.add(self.t_ms, {s: row[s] for s in self.signals if s in row}, self.plant.state())
        self.plant.step(self.outputs, dt)
        self.t_ms += dt

    @property
    def finished(self) -> bool:
        return self.scenario is not None and self.t_ms > self.scenario.duration_ms

    def result(self, error: str | None = None) -> ScenarioResult:
        sc = self.scenario
        checks: list[CheckResult] = []
        if sc is not None and error is None:
            for fn in sc.checks:
                try:
                    checks.append(fn(self.trace))
                except Exception as e:
                    checks.append(CheckResult(getattr(fn, "__name__", "check"), False, f"check failed to run: {e}"))
        passed = error is None and all(c.passed for c in checks)
        return ScenarioResult(
            sc.name if sc else "free_run",
            sc.title if sc else "Free run",
            sc.description if sc else "",
            passed,
            checks,
            error,
            self.trace,
            [s for s in self.signals if self.trace.rows and s in self.trace.rows[0]] or self.signals,
        )
