"""The I/O bridge: how a PLC program reaches its machine.

A PLC scan is always the same three steps: read the input image, execute the program, write the
output image. :class:`IOBridge` is that boundary. A station can be backed by

* the built-in Python plant (:class:`PlantBridge`, deterministic lockstep),
* a Modbus TCP I/O device (:class:`~plcwright.bridge.modbus.ModbusBridge`): the ROS 2 / Gazebo digital
  twin, ``plcwright io serve``, an ESP32 remote-I/O board or any real Modbus I/O island,
* anything else that can produce inputs and accept outputs (:class:`MemoryBridge` for tests and forcing).

Signal names are the *station* signal names (``CONVEYOR``, ``PART_AT_PICK`` ...); the mapping to the
program's own variable names is the station :class:`~plcwright.stations.base.Binding`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any

from ..sim.core import Scenario, ScenarioResult
from ..sim.player import ScenarioPlayer
from ..stations.base import Plant, Station


class IOBridgeError(RuntimeError):
    """The field side is unreachable or answered with an error."""


class IOBridge(ABC):
    #: True when the bridge owns the clock: ``advance()`` moves the machine forward by exactly one scan,
    #: so a run is reproducible. False for free-running backends (real time, Gazebo, hardware).
    lockstep: bool = False

    def open(self) -> None:  # noqa: B027 - optional hook
        """Connect to the field side."""

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release the connection."""

    @abstractmethod
    def read_inputs(self) -> dict[str, Any]:
        """Return the current input image: station signal name -> value."""

    @abstractmethod
    def write_outputs(self, outputs: Mapping[str, Any]) -> None:
        """Publish the output image computed by the last scan."""

    def advance(self, dt_ms: int) -> None:  # noqa: B027 - optional hook
        """Let the machine move on by ``dt_ms`` (lockstep backends only; real-time backends ignore it)."""

    def __enter__(self) -> IOBridge:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class MemoryBridge(IOBridge):
    """A plain in-memory I/O image. Inputs are set by the caller (tests, forcing, an HMI)."""

    lockstep = True

    def __init__(self, inputs: Mapping[str, Any] | None = None):
        self.inputs: dict[str, Any] = dict(inputs or {})
        self.outputs: dict[str, Any] = {}
        self.history: list[dict[str, Any]] = []
        self.t_ms = 0

    def read_inputs(self) -> dict[str, Any]:
        return dict(self.inputs)

    def write_outputs(self, outputs: Mapping[str, Any]) -> None:
        self.outputs = dict(outputs)
        self.history.append({"t_ms": self.t_ms, **self.outputs})

    def advance(self, dt_ms: int) -> None:
        self.t_ms += dt_ms


class PlantBridge(IOBridge):
    """The built-in Python plant of a station, stepped in lockstep with the PLC scan.

    Pass a ``scenario`` to play its operator and plant events and get a checked
    :class:`~plcwright.sim.ScenarioResult` from :meth:`result`; without one, drive the operator inputs
    yourself with :meth:`press` / :meth:`set`."""

    lockstep = True

    def __init__(self, station: Station, scenario: Scenario | None = None, scan_ms: int = 10, **plant_init: Any):
        self.station = station
        self.player = ScenarioPlayer(station, scenario, scan_ms=scan_ms, **plant_init)
        self._inputs: dict[str, Any] = {}
        self._outputs: dict[str, Any] = {}

    @property
    def plant(self) -> Plant:
        return self.player.plant

    @property
    def t_ms(self) -> int:
        return self.player.t_ms

    def press(self, signal: str, duration_ms: int = 200) -> None:
        """Hold a push-button for ``duration_ms`` of machine time."""
        self.player.press(signal, duration_ms)

    def set(self, signal: str, value: Any) -> None:
        self.player.set(signal, value)

    def read_inputs(self) -> dict[str, Any]:
        self._inputs = self.player.inputs()
        return dict(self._inputs)

    def write_outputs(self, outputs: Mapping[str, Any]) -> None:
        self._outputs = dict(outputs)

    def advance(self, dt_ms: int) -> None:
        self.player.step(self._inputs, self._outputs, dt_ms)

    def result(self, error: str | None = None) -> ScenarioResult:
        return self.player.result(error)
