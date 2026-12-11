"""Fault models for chaos testing: what can go wrong with real field wiring and PLCs."""

from __future__ import annotations

import random
import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any

KINDS = ("stuck", "break", "chatter", "delay", "freeze", "noise", "jitter", "blip")


class FaultSpecError(ValueError):
    """A --fault specification could not be understood."""


@dataclass
class Fault:
    """One injected fault.

    kind     stuck | break | chatter | delay | freeze | noise | jitter | blip
    signal   station signal name (not used by jitter / blip)
    value    stuck value, delay / chatter period / jitter max (ms), noise amplitude
    start_ms when the fault appears (None: one third into the scenario)
    end_ms   when it disappears (None: never; blip: power returns)
    """

    kind: str
    signal: str = ""
    value: Any = None
    start_ms: int | None = None
    end_ms: int | None = None
    seed: int = 0
    # runtime state
    _hist: deque = field(default_factory=deque, repr=False, compare=False)
    _frozen: Any = field(default=None, repr=False, compare=False)
    _rng: random.Random | None = field(default=None, repr=False, compare=False)

    @property
    def label(self) -> str:
        at = "" if self.start_ms is None else f" @{self.start_ms / 1000:g}s"
        until = "" if self.end_ms is None else f"-{self.end_ms / 1000:g}s"
        if self.kind == "stuck":
            return f"{self.signal} stuck {'ON' if self.value else 'OFF'}{at}{until}"
        if self.kind == "break":
            return f"wire break on {self.signal}{at}{until}"
        if self.kind == "chatter":
            return f"{self.signal} chatters every {self.value} ms{at}{until}"
        if self.kind == "delay":
            return f"{self.signal} delayed by {self.value} ms{at}{until}"
        if self.kind == "freeze":
            return f"{self.signal} frozen{at}{until}"
        if self.kind == "noise":
            return f"{self.signal} noise ±{self.value:g}{at}{until}"
        if self.kind == "jitter":
            return f"scan-time jitter up to {self.value} ms"
        if self.kind == "blip":
            d = (self.end_ms - self.start_ms) if self.end_ms is not None and self.start_ms is not None else 200
            return f"PLC power blip ({d} ms){at}"
        return self.kind  # pragma: no cover

    @property
    def spec(self) -> str:
        """The fault as a spec string that :func:`parse_fault` reads back (``stuck:BOX_SENSOR=1@2000ms``)."""
        out = self.kind + (f":{self.signal}" if self.signal else "")
        if self.kind == "stuck":
            out += "=1" if self.value else "=0"
        elif self.kind in ("chatter", "delay", "jitter") and self.value is not None:
            out += f"={int(self.value)}ms"
        elif self.kind == "noise" and self.value is not None:
            out += f"={float(self.value):g}"
        if self.start_ms is not None:
            out += f"@{self.start_ms}ms"
            if self.end_ms is not None:
                out += f"+{self.end_ms - self.start_ms}ms"
        return out

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "signal": self.signal,
            "value": self.value,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "label": self.label,
            "spec": self.spec,
        }

    def resolved(self, duration_ms: int) -> Fault:
        """Copy with concrete start/end times for a scenario of `duration_ms`."""
        start = self.start_ms if self.start_ms is not None else (duration_ms // 3 // 10) * 10
        end = self.end_ms
        if self.kind == "blip" and end is None:
            end = start + 200
        if self.kind == "chatter" and end is None:
            end = start + 1000
        if self.kind == "jitter":
            start = 0
        return Fault(self.kind, self.signal, self.value, start, end, self.seed)

    def active(self, t: int) -> bool:
        return self.start_ms is not None and t >= self.start_ms and (self.end_ms is None or t < self.end_ms)

    def apply(self, t: int, true_value: Any, inverted: bool) -> Any:
        """Value the PLC sees for this fault's signal at time t."""
        if self.kind == "delay":  # a transport/filter delay line: the PLC sees the value from `value` ms ago
            self._hist.append((t, true_value))
            target = t - int(self.value)
            while len(self._hist) > 1 and self._hist[1][0] <= target:
                self._hist.popleft()
            return self._hist[0][1] if self.active(t) else true_value
        if not self.active(t):
            self._frozen = true_value
            return true_value
        if self.kind == "stuck":
            return self.value
        if self.kind == "break":  # the PLC input reads 0 V: FALSE at the program variable
            return bool(inverted)
        if self.kind == "chatter":
            period = max(1, int(self.value or 20))
            phase = ((t - (self.start_ms or 0)) // period) % 2
            return (not true_value) if phase == 0 else true_value
        if self.kind == "freeze":
            return self._frozen
        if self.kind == "noise":
            if self._rng is None:
                self._rng = random.Random(self.seed)
            return float(true_value) + self._rng.uniform(-float(self.value), float(self.value))
        return true_value


_TIME = r"(\d+(?:\.\d+)?)\s*(ms|s)?"


def _ms(num: str, unit: str | None) -> int:
    return int(float(num) * (1 if unit == "ms" else 1000)) if unit else int(float(num))


def parse_fault(spec: str) -> Fault:
    """Parse a fault spec such as ``stuck:BOX_SENSOR=1@2s``, ``break:E_STOP``, ``chatter:BOX_SENSOR=20ms@1s+1s``,
    ``delay:BOX_SENSOR=300ms``, ``freeze:LEVEL_PCT@5s``, ``noise:LEVEL_PCT=5``, ``jitter=50ms`` or ``blip@3s+200ms``."""
    s = spec.strip()
    m = re.fullmatch(
        r"(?P<kind>[a-z]+)(?::(?P<sig>[A-Za-z_][A-Za-z0-9_]*))?"
        rf"(?:=(?P<val>[^@+]+))?(?:@{_TIME})?(?:\+{_TIME})?",
        s,
    )
    if not m or m["kind"] not in KINDS:
        raise FaultSpecError(f"cannot read fault '{spec}'; kinds: {', '.join(KINDS)}")
    g = m.groups()
    kind, sig, val = m["kind"], (m["sig"] or "").upper(), m["val"]
    start = _ms(g[3], g[4]) if g[3] else None
    end = start + _ms(g[5], g[6]) if (g[5] and start is not None) else None
    if kind not in ("jitter", "blip") and not sig:
        raise FaultSpecError(f"fault '{spec}' needs a signal, e.g. {kind}:BOX_SENSOR")
    value: Any = None
    if kind == "stuck":
        if val is None or val.strip().upper() not in ("1", "0", "TRUE", "FALSE", "ON", "OFF"):
            raise FaultSpecError(f"stuck fault '{spec}' needs =1 or =0")
        value = val.strip().upper() in ("1", "TRUE", "ON")
    elif kind in ("chatter", "delay", "jitter"):
        tm = re.fullmatch(_TIME, (val or {"chatter": "20ms", "delay": "300ms", "jitter": "50ms"}[kind]).strip())
        if not tm:
            raise FaultSpecError(f"fault '{spec}': cannot read time '{val}'")
        value = _ms(tm[1], tm[2] or "ms")
    elif kind == "noise":
        try:
            value = float(val or 5)
        except ValueError:
            raise FaultSpecError(f"fault '{spec}': noise amplitude must be a number") from None
    elif kind == "blip" and g[5] and start is None:
        raise FaultSpecError("blip duration needs a start time, e.g. blip@3s+200ms")
    return Fault(kind, sig, value, start, end)


def default_faults(station: Any, binding: Any) -> list[Fault]:
    """The standard single-fault catalogue for a station/program binding."""
    out: list[Fault] = []
    trips = {station.estop, station.stop, "OVERLOAD"}
    for sig in station.inputs:
        if sig.name not in binding.mapped:
            continue
        if sig.name in trips:
            out.append(Fault("break", sig.name))
        elif sig.operator:
            out.append(Fault("stuck", sig.name, True))
        elif sig.type == "BOOL":
            out += [
                Fault("stuck", sig.name, False),
                Fault("stuck", sig.name, True),
                Fault("chatter", sig.name, 20, end_ms=None),
                Fault("delay", sig.name, 300),
            ]
        else:
            out += [Fault("freeze", sig.name), Fault("noise", sig.name, 5.0)]
    out.append(Fault("jitter", value=50))
    out.append(Fault("blip"))
    return out
