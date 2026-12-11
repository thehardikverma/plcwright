"""Core simulation engine: events, trace, checks and the scan loop."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..st import ast as A
from ..st.interpreter import Interpreter, STRuntimeError

if TYPE_CHECKING:  # pragma: no cover
    from ..stations.base import Binding, Station

DEFAULT_SCAN_MS = 10


# ---------------------------------------------------------------- events
@dataclass
class Event:
    at_ms: int


@dataclass
class Press(Event):
    """Operator presses a push-button for `duration_ms`."""

    signal: str = ""
    duration_ms: int = 200


@dataclass
class Set(Event):
    """Operator sets a (maintained) input to a value, e.g. E_STOP pressed."""

    signal: str = ""
    value: Any = True


@dataclass
class PlantEvent(Event):
    """Something happens in the plant, e.g. a box is placed on the belt."""

    name: str = ""
    args: dict = field(default_factory=dict)


# ---------------------------------------------------------------- trace
@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


class Trace:
    """Recorded scan-by-scan history of station signals and plant state."""

    def __init__(self, scan_ms: int):
        self.scan_ms = scan_ms
        self.times: list[int] = []
        self.rows: list[dict] = []  # station-signal name -> value
        self.plant: list[dict] = []  # plant state per scan
        self.notes: list[tuple[int, str]] = []  # (t, text) plant/operator events

    def add(self, t: int, row: dict, plant: dict) -> None:
        self.times.append(t)
        self.rows.append(row)
        self.plant.append(plant)

    # -- queries -------------------------------------------------------
    def index_at(self, t: int) -> int:
        lo, hi = 0, len(self.times) - 1
        if hi < 0 or t < self.times[0]:
            return -1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.times[mid] <= t:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def value(self, sig: str, t: int) -> Any:
        i = self.index_at(t)
        return None if i < 0 else self.rows[i].get(sig)

    def first_time(self, sig: str, value: Any, after: int = 0, before: int | None = None) -> int | None:
        for t, r in zip(self.times, self.rows):
            if t < after:
                continue
            if before is not None and t > before:
                return None
            if r.get(sig) == value:
                return t
        return None

    def violation(self, sig: str, value: Any, start: int, end: int) -> int | None:
        """First time in [start, end] where sig != value (None if it held)."""
        for t, r in zip(self.times, self.rows):
            if start <= t <= end and r.get(sig) != value:
                return t
        return None

    def edges(self, sig: str, rising: bool = True) -> list[int]:
        out, prev = [], None
        for t, r in zip(self.times, self.rows):
            v = bool(r.get(sig))
            if prev is not None and v != prev and v == rising:
                out.append(t)
            prev = v
        return out

    def last_plant(self) -> dict:
        return self.plant[-1] if self.plant else {}

    def changes(self) -> list[dict]:
        """Compact timeline: only the scans where something changed."""
        out: list[dict] = []
        prev: dict = {}
        notes = sorted(self.notes)
        ni = 0
        for t, r in zip(self.times, self.rows):
            while ni < len(notes) and notes[ni][0] <= t:
                out.append({"t_ms": notes[ni][0], "kind": "event", "text": notes[ni][1]})
                ni += 1
            for k, v in r.items():
                if k in prev and prev[k] != v:
                    if isinstance(v, bool):
                        text = f"{k} {'ON' if v else 'OFF'}"
                    else:
                        text = f"{k} = {_fmt(v)}"
                    out.append({"t_ms": t, "kind": "signal", "signal": k, "value": v, "text": text})
            prev = r
        return out

    def series(self, signals: list[str], max_points: int = 600) -> dict:
        """Down-sampled per-signal series for charts (keeps every change)."""
        series: dict[str, list] = {s: [] for s in signals}
        last: dict[str, Any] = {}
        step = max(1, len(self.times) // max_points)
        for i, (t, r) in enumerate(zip(self.times, self.rows)):
            for s in signals:
                v = r.get(s)
                if s not in last or last[s] != v or (i % step == 0 and not isinstance(v, bool)):
                    series[s].append([t, v])
                    last[s] = v
        end = self.times[-1] if self.times else 0
        for s in signals:
            if series[s] and series[s][-1][0] != end:
                series[s].append([end, last.get(s)])
        return series


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:.1f}"
    return str(v)


# ---------------------------------------------------------------- scenarios
CheckFn = Callable[[Trace], CheckResult]


@dataclass
class Scenario:
    name: str
    title: str
    description: str
    duration_ms: int
    events: Sequence[Event]
    checks: Sequence[CheckFn]
    plant_init: dict = field(default_factory=dict)


@dataclass
class ScenarioResult:
    name: str
    title: str
    description: str
    passed: bool
    checks: list[CheckResult]
    error: str | None
    trace: Trace
    signals: list[str]

    def to_dict(self, include_series: bool = True) -> dict:
        d: dict = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "passed": self.passed,
            "error": self.error,
            "checks": [c.to_dict() for c in self.checks],
            "timeline": self.trace.changes(),
            "duration_ms": self.trace.times[-1] if self.trace.times else 0,
            "signals": self.signals,
        }
        if include_series:
            d["series"] = self.trace.series(self.signals)
        return d


def run_scenario(
    program: A.Program,
    station: Station,
    scenario: Scenario,
    binding: Binding | None = None,
    scan_ms: int = DEFAULT_SCAN_MS,
) -> ScenarioResult:
    binding = binding or station.bind(program)
    interp = Interpreter(program)
    plant = station.make_plant()
    plant.reset(**scenario.plant_init)
    trace = Trace(scan_ms)

    operator: dict[str, Any] = {s.name: s.default for s in station.inputs if s.operator}
    presses: list[tuple[int, int, str]] = []
    events = sorted(scenario.events, key=lambda e: e.at_ms)
    ei = 0
    error = None
    signals = [s.name for s in station.inputs + station.outputs if s.name in binding.mapped]

    for k in range(scenario.duration_ms // scan_ms + 1):
        t = k * scan_ms
        while ei < len(events) and events[ei].at_ms <= t:
            ev = events[ei]
            ei += 1
            if isinstance(ev, Press):
                operator[ev.signal] = True
                presses.append((t + ev.duration_ms, 0, ev.signal))
                trace.notes.append((t, f"operator presses {ev.signal}"))
            elif isinstance(ev, Set):
                operator[ev.signal] = ev.value
                trace.notes.append((t, f"operator sets {ev.signal} = {ev.value}"))
            elif isinstance(ev, PlantEvent):
                note = plant.event(ev.name, **ev.args)
                trace.notes.append((t, note or ev.name))
        for p in [p for p in presses if p[0] <= t]:
            operator[p[2]] = False
            presses.remove(p)

        station_inputs = {**plant.sensors(), **operator}
        binding.write_inputs(interp, station_inputs)
        try:
            interp.scan(t)
        except STRuntimeError as e:
            error = f"runtime error at t={t} ms: {e}"
            break
        outputs = binding.read_outputs(interp, station)
        row = {**station_inputs, **outputs}
        row = {s: row[s] for s in signals if s in row}
        trace.add(t, row, plant.state())
        plant.step(outputs, scan_ms)

    checks: list[CheckResult] = []
    if error is None:
        for fn in scenario.checks:
            try:
                checks.append(fn(trace))
            except Exception as e:  # a broken check should never crash the run
                checks.append(CheckResult(getattr(fn, "__name__", "check"), False, f"check failed to run: {e}"))
    passed = error is None and all(c.passed for c in checks)
    return ScenarioResult(scenario.name, scenario.title, scenario.description, passed, checks, error, trace, signals)


def simulate(
    program: A.Program, station: Station, task: str = "", only: list[str] | None = None, scan_ms: int = DEFAULT_SCAN_MS
) -> list[ScenarioResult]:
    binding = station.bind(program)
    results = []
    for sc in station.scenarios(program, binding, task):
        if only and sc.name not in only:
            continue
        results.append(run_scenario(program, station, sc, binding, scan_ms))
    return results


# ---------------------------------------------------------------- check helpers
def fmt_t(t: int | None) -> str:
    return "never" if t is None else f"{t / 1000:.2f} s"


def becomes_within(sig: str, value: Any, at: int, within_ms: int, label: str = "") -> CheckFn:
    def check(tr: Trace) -> CheckResult:
        t = tr.first_time(sig, value, after=at)
        ok = t is not None and t - at <= within_ms
        name = label or f"{sig} becomes {value} within {within_ms} ms of t={fmt_t(at)}"
        detail = f"{sig} never became {value}" if t is None else f"{sig} became {value} at {fmt_t(t)} (+{t - at} ms)"
        return CheckResult(name, ok, detail)

    return check


def stays(sig: str, value: Any, start: int, end: int, label: str = "") -> CheckFn:
    def check(tr: Trace) -> CheckResult:
        v = tr.violation(sig, value, start, end)
        name = label or f"{sig} stays {value} from {fmt_t(start)} to {fmt_t(end)}"
        return CheckResult(name, v is None, "held" if v is None else f"changed at {fmt_t(v)}")

    return check


def never_both(a: str, b: str, label: str = "") -> CheckFn:
    def check(tr: Trace) -> CheckResult:
        for t, r in zip(tr.times, tr.rows):
            if r.get(a) and r.get(b):
                return CheckResult(label or f"{a} and {b} never ON together", False, f"both ON at {fmt_t(t)}")
        return CheckResult(label or f"{a} and {b} never ON together", True, "held")

    return check


def all_off_within(signals: list[str], at: int, within_ms: int, label: str) -> CheckFn:
    def check(tr: Trace) -> CheckResult:
        bad = []
        for s in signals:
            t = tr.first_time(s, False, after=at)
            if t is None or t - at > within_ms:
                bad.append(f"{s} at {fmt_t(t)}")
        return CheckResult(label, not bad, "all de-energised" if not bad else "late: " + ", ".join(bad))

    return check


def plant_check(label: str, fn: Callable[[Trace], tuple[bool, str]]) -> CheckFn:
    def check(tr: Trace) -> CheckResult:
        ok, detail = fn(tr)
        return CheckResult(label, ok, detail)

    return check
