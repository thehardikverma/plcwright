"""Map station signals onto a Modbus register image (and onto OpenPLC located variables).

Default layout, in station signal order (this is what ``plcwright io map`` prints):

==================  ==========================  =================  ========================
Station signal      Modbus area (on the device)  OpenPLC master      Direction
==================  ==========================  =================  ========================
BOOL input          discrete input  n            ``%IX100.0`` + n    device -> PLC
INT / REAL input    input register  n            ``%IW100`` + n      device -> PLC
BOOL output         coil  n                      ``%QX100.0`` + n    PLC -> device
INT / REAL output   holding register  n          ``%QW100`` + n      PLC -> device
==================  ==========================  =================  ========================

The *device* (ROS 2 cell, ``plcwright io serve``, an ESP32) is the Modbus server, the PLC is the client,
exactly like OpenPLC's "slave devices" and like a remote-I/O island on a real machine. REAL values are
sent as signed 16-bit integers multiplied by ``scale``.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..stations.base import Station

AREAS = ("di", "ir", "coil", "hr")
OPENPLC_BASE = 100  # OpenPLC maps its first slave device to %IX100.0 / %QX100.0 / %IW100 / %QW100
SYNC_REGISTER = 1000  # holding register used for lockstep co-simulation (see ModbusBridge)


@dataclass(frozen=True)
class IOPoint:
    signal: str
    type: str  # BOOL, INT, REAL
    area: str  # di, ir, coil, hr
    index: int
    scale: float = 1.0
    description: str = ""

    @property
    def is_input(self) -> bool:
        return self.area in ("di", "ir")

    def openplc_address(self, base: int = OPENPLC_BASE) -> str:
        if self.area == "di":
            return f"%IX{base + self.index // 8}.{self.index % 8}"
        if self.area == "coil":
            return f"%QX{base + self.index // 8}.{self.index % 8}"
        return f"%{'I' if self.area == 'ir' else 'Q'}W{base + self.index}"

    def encode(self, value: Any) -> int:
        """Python value -> raw bit (0/1) or 16-bit register."""
        if self.area in ("di", "coil"):
            return 1 if value else 0
        raw = round(float(value or 0) * self.scale)
        if not -32768 <= raw <= 65535:
            raise OverflowError(f"{self.signal} = {value} does not fit a 16-bit register (scale {self.scale})")
        return raw & 0xFFFF

    def decode(self, raw: int) -> Any:
        if self.area in ("di", "coil"):
            return bool(raw)
        v = raw - 0x10000 if raw & 0x8000 else raw  # signed 16-bit
        if self.type == "BOOL":
            return bool(v)
        if self.type in ("REAL", "LREAL"):
            return v / self.scale
        return round(v / self.scale) if self.scale != 1 else v


@dataclass
class IOMap:
    points: list[IOPoint] = field(default_factory=list)
    station: str = ""
    sync_register: int = SYNC_REGISTER

    # -- construction --------------------------------------------------------------
    @classmethod
    def for_station(cls, station: Station, real_scale: float = 100.0) -> IOMap:
        pts: list[IOPoint] = []
        counters = dict.fromkeys(AREAS, 0)
        for sig, is_in in [(s, True) for s in station.inputs] + [(s, False) for s in station.outputs]:
            bit = sig.type == "BOOL"
            area = ("di" if bit else "ir") if is_in else ("coil" if bit else "hr")
            scale = real_scale if sig.type in ("REAL", "LREAL") else 1.0
            pts.append(IOPoint(sig.name, sig.type, area, counters[area], scale, sig.description))
            counters[area] += 1
        return cls(pts, station.id)

    @classmethod
    def from_dict(cls, d: dict) -> IOMap:
        pts = [IOPoint(**p) for p in d.get("points", [])]
        m = cls(pts, d.get("station", ""), int(d.get("sync_register", SYNC_REGISTER)))
        m.validate()
        return m

    @classmethod
    def load(cls, path: str | Path) -> IOMap:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def to_dict(self) -> dict:
        return {
            "station": self.station,
            "sync_register": self.sync_register,
            "points": [asdict(p) for p in self.points],
        }

    def validate(self) -> None:
        seen: dict[tuple[str, int], str] = {}
        names: set[str] = set()
        for p in self.points:
            if p.area not in AREAS:
                raise ValueError(f"{p.signal}: unknown Modbus area '{p.area}' (use one of {', '.join(AREAS)})")
            if p.index < 0 or p.index > 0xFFFF:
                raise ValueError(f"{p.signal}: address {p.index} is out of range")
            if p.signal in names:
                raise ValueError(f"signal {p.signal} is mapped twice")
            key = (p.area, p.index)
            if key in seen:
                raise ValueError(f"{p.signal} and {seen[key]} share {p.area} {p.index}")
            if p.area == "hr" and p.index == self.sync_register:
                raise ValueError(f"{p.signal} uses the sync register {self.sync_register}")
            seen[key] = p.signal
            names.add(p.signal)

    # -- queries ---------------------------------------------------------------------
    def area(self, area: str) -> list[IOPoint]:
        return [p for p in self.points if p.area == area]

    def size(self, area: str) -> int:
        pts = self.area(area)
        return max(p.index for p in pts) + 1 if pts else 0

    @property
    def inputs(self) -> list[IOPoint]:
        return [p for p in self.points if p.is_input]

    @property
    def outputs(self) -> list[IOPoint]:
        return [p for p in self.points if not p.is_input]

    def table(self) -> str:
        rows = [f"{'signal':<16} {'type':<5} {'modbus':<12} {'openplc':<10} description"]
        names = {"di": "DI", "ir": "IR", "coil": "COIL", "hr": "HR"}
        for p in self.points:
            rows.append(
                f"{p.signal:<16} {p.type:<5} {names[p.area] + ' ' + str(p.index):<12} "
                f"{p.openplc_address():<10} {p.description}"
            )
        rows.append(f"{'(sync)':<16} {'INT':<5} {'HR ' + str(self.sync_register):<12} {'':<10} lockstep tick counter")
        return "\n".join(rows)

    def openplc_declarations(self, base: int = OPENPLC_BASE) -> str:
        """VAR blocks with located variables for an OpenPLC program that polls this device."""
        lines = ["VAR_INPUT"]  # OpenPLC accepts located I/O in plain VAR; VAR_INPUT keeps PLCwright's binding
        for p in self.inputs:
            lines.append(f"    {p.signal} AT {p.openplc_address(base)} : {_st_type(p)};")
        lines += ["END_VAR", "VAR_OUTPUT"]
        for p in self.outputs:
            lines.append(f"    {p.signal} AT {p.openplc_address(base)} : {_st_type(p)};")
        lines.append("END_VAR")
        return "\n".join(lines)


def _st_type(p: IOPoint) -> str:
    return "BOOL" if p.area in ("di", "coil") else "INT"
