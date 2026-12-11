"""Chaos runner: replay a station's scenarios with injected faults and judge safety on the *true* signals."""

from __future__ import annotations

import random
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ..sim.core import DEFAULT_SCAN_MS, PlantEvent, Press, Scenario, Set, Trace
from ..st import ast as A
from ..st.interpreter import Interpreter, STRuntimeError
from .faults import Fault, default_faults

HAZARD_KEYS = ("overflowed", "short_circuit")
ALARM_OUTPUTS = ("FAULT_LAMP", "ALARM")


@dataclass
class Violation:
    oracle: str  # estop | interlock | unexpected_start | hazard | runtime
    t_ms: int
    message: str
    severity: str = "ERROR"
    subject: str = ""  # the output / pair / hazard concerned

    @property
    def key(self) -> tuple[str, str]:
        return (self.oracle, self.subject)

    def to_dict(self) -> dict:
        return {
            "oracle": self.oracle,
            "subject": self.subject,
            "t_ms": self.t_ms,
            "message": self.message,
            "severity": self.severity,
        }


@dataclass
class RunResult:
    scenario: str
    faults: list[Fault]
    violations: list[Violation]
    failed_checks: list[str]
    alarm_raised: bool
    trace: Trace

    @property
    def safe(self) -> bool:
        return not [v for v in self.violations if v.severity == "ERROR"]

    def to_dict(self) -> dict:
        return {
            "scenario": self.scenario,
            "faults": [f.to_dict() for f in self.faults],
            "violations": [v.to_dict() for v in self.violations],
            "failed_checks": self.failed_checks,
            "alarm_raised": self.alarm_raised,
        }


@dataclass
class Finding:
    fault: str
    scenario: str
    severity: str
    oracle: str
    message: str
    hint: str
    faults: list[Fault] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "fault": self.fault,
            "scenario": self.scenario,
            "severity": self.severity,
            "oracle": self.oracle,
            "message": self.message,
            "hint": self.hint,
            "faults": [f.to_dict() for f in self.faults],
        }


@dataclass
class FaultSummary:
    fault: Fault
    runs: int = 0
    unsafe_runs: int = 0
    warnings: int = 0
    degraded_runs: int = 0
    detected_runs: int = 0

    def to_dict(self) -> dict:
        return {
            "fault": self.fault.label,
            "runs": self.runs,
            "unsafe_runs": self.unsafe_runs,
            "warnings": self.warnings,
            "degraded_runs": self.degraded_runs,
            "detected_runs": self.detected_runs,
        }


@dataclass
class ChaosReport:
    program: str
    station: str
    baseline: list[RunResult]
    summaries: list[FaultSummary]
    findings: list[Finding]
    runs: int
    seconds: float
    seed: int
    fuzz_runs: int = 0
    fuzz_unsafe: int = 0

    @property
    def safe_runs(self) -> int:
        return self.runs - sum(s.unsafe_runs for s in self.summaries) - self.fuzz_unsafe

    @property
    def score(self) -> float:
        """Share of fault runs in which no new safety violation appeared (0..100); 0 if unsafe without faults."""
        if not self.baseline_safe:
            return 0.0
        return 100.0 * self.safe_runs / self.runs if self.runs else 100.0

    @property
    def baseline_safe(self) -> bool:
        return all(r.safe for r in self.baseline)

    @property
    def ok(self) -> bool:
        return self.baseline_safe and not [f for f in self.findings if f.severity == "ERROR"]

    def to_dict(self) -> dict:
        return {
            "program": self.program,
            "station": self.station,
            "ok": self.ok,
            "score": round(self.score, 1),
            "runs": self.runs,
            "fuzz_runs": self.fuzz_runs,
            "fuzz_unsafe": self.fuzz_unsafe,
            "seed": self.seed,
            "seconds": round(self.seconds, 2),
            "baseline_safe": self.baseline_safe,
            "baseline": [r.to_dict() for r in self.baseline],
            "faults": [s.to_dict() for s in self.summaries],
            "findings": [f.to_dict() for f in self.findings],
        }


# ---------------------------------------------------------------- one run
def run_with_faults(
    program: A.Program,
    station: Any,
    scenario: Scenario,
    faults: Sequence[Fault] = (),
    binding: Any = None,
    scan_ms: int = DEFAULT_SCAN_MS,
    seed: int = 0,
) -> RunResult:
    """Run one scenario with faults injected between the plant/operator and the PLC inputs."""
    binding = binding or station.bind(program)
    faults = [f.resolved(scenario.duration_ms) for f in faults]
    rng = random.Random(seed)
    jitter = max([int(f.value) for f in faults if f.kind == "jitter"] or [0])
    blips = [f for f in faults if f.kind == "blip"]
    by_signal: dict[str, list[Fault]] = {}
    for f in faults:
        if f.signal:
            by_signal.setdefault(f.signal, []).append(f)

    interp = Interpreter(program)
    plant = station.make_plant()
    plant.reset(**scenario.plant_init)
    trace = Trace(scan_ms)
    operator: dict[str, Any] = {s.name: s.default for s in station.inputs if s.operator}
    presses: list[tuple[int, str]] = []
    events = sorted(scenario.events, key=lambda e: e.at_ms)
    ei = 0
    signals = [s.name for s in station.inputs + station.outputs if s.name in binding.mapped]
    out_names = [s.name for s in station.outputs if s.name in binding.mapped]
    violations: list[Violation] = []
    seen_rows: list[dict] = []
    powered = True
    t = 0
    while t <= scenario.duration_ms:
        while ei < len(events) and events[ei].at_ms <= t:
            ev = events[ei]
            ei += 1
            if isinstance(ev, Press):
                operator[ev.signal] = True
                presses.append((t + ev.duration_ms, ev.signal))
                trace.notes.append((t, f"operator presses {ev.signal}"))
            elif isinstance(ev, Set):
                operator[ev.signal] = ev.value
                trace.notes.append((t, f"operator sets {ev.signal} = {ev.value}"))
            elif isinstance(ev, PlantEvent):
                trace.notes.append((t, plant.event(ev.name, **ev.args) or ev.name))
        for p in [p for p in presses if p[0] <= t]:
            operator[p[1]] = False
            presses.remove(p)

        true_inputs = {**plant.sensors(), **operator}
        seen = dict(true_inputs)
        for sig, fs in by_signal.items():
            if sig in seen:
                for f in fs:
                    seen[sig] = f.apply(t, seen[sig], sig in binding.inverted)
        was_powered = powered
        powered = not any(b.active(t) for b in blips)
        if powered and not was_powered:
            interp = Interpreter(program)  # PLC reboots: all non-retained memory is lost
            trace.notes.append((t, "PLC power restored (cold restart)"))
        elif was_powered and not powered:
            trace.notes.append((t, "PLC loses power"))
        if powered:
            binding.write_inputs(interp, seen)
            try:
                interp.scan(t)
            except STRuntimeError as e:
                violations.append(Violation("runtime", t, f"runtime error: {e}", "ERROR", "program"))
                break
            outputs = binding.read_outputs(interp, station)
        else:
            outputs = dict.fromkeys(out_names, False)
            for s in station.outputs:
                if s.name in outputs and s.type != "BOOL":
                    outputs[s.name] = 0
        row = {**true_inputs, **outputs}
        trace.add(t, {s: row[s] for s in signals if s in row}, plant.state())
        seen_rows.append(seen)
        dt = scan_ms if not jitter else rng.randrange(scan_ms, max(scan_ms, jitter) + 1, scan_ms)
        plant.step(outputs, dt)
        t += dt

    violations += _judge(station, binding, trace, faults, seen_rows)
    failed: list[str] = []
    if not any(v.oracle == "runtime" for v in violations):
        for fn in scenario.checks:
            try:
                r = fn(trace)
            except Exception:  # a scenario check written for the healthy machine may not cope with faults
                continue
            if not r.passed:
                failed.append(r.name)
    alarms = [a for a in ALARM_OUTPUTS if a in binding.mapped]
    alarm = any(any(r.get(a) for a in alarms) for r in trace.rows)
    return RunResult(scenario.name, faults, violations, failed, alarm, trace)


def _active(station: Any, binding: Any, sig: str | None, row: dict) -> bool:
    return bool(sig and sig in binding.mapped and row.get(sig))


def _judge(
    station: Any, binding: Any, trace: Trace, faults: Sequence[Fault], seen_rows: Sequence[dict] = ()
) -> list[Violation]:
    """Safety oracles evaluated on the true operator/plant signals.

    A START button that *becomes* stuck produces one rising edge the PLC cannot tell from a real press, so
    that edge counts as a press; a restart later on (e.g. when an E-STOP is released while START is still
    stuck) does not."""
    out: list[Violation] = []
    safe = [s for s in station.safe_outputs if s in binding.mapped]
    runs = [s for s in station.run_outputs if s in binding.mapped]
    faulty = {f.signal for f in faults if f.signal}
    blips = [f for f in faults if f.kind == "blip"]
    reported: set[tuple[str, str]] = set()

    def add(oracle: str, key: str, t: int, msg: str, severity: str = "ERROR") -> None:
        if (oracle, key) not in reported:
            reported.add((oracle, key))
            out.append(Violation(oracle, t, msg, severity, key))

    since_start = False
    prev: dict = {}
    prev_seen_start = False
    hazards_seen: set[str] = set()
    for i, (t, row) in enumerate(zip(trace.times, trace.rows)):
        estop_now = _active(station, binding, station.estop, row)
        estop_prev = _active(station, binding, station.estop, prev) if prev else False
        if estop_now and estop_prev:
            for o in safe:
                if row.get(o):
                    sev = "WARNING" if station.estop in faulty else "ERROR"
                    add("estop", o, t, f"{o} is ON at {t / 1000:.2f} s while {station.estop} is active", sev)
        for a, b in station.interlocks:
            if row.get(a) and row.get(b):
                add("interlock", f"{a}/{b}", t, f"{a} and {b} are ON together at {t / 1000:.2f} s")
        plant = trace.plant[i]
        for k in HAZARD_KEYS:
            if plant.get(k) and k not in hazards_seen:
                hazards_seen.add(k)
                add("hazard", k, t, f"plant hazard: {k.replace('_', ' ')} at {t / 1000:.2f} s")
        if station.start and station.start in binding.mapped and not station.auto_resume:
            stop_now = (
                estop_now or _active(station, binding, station.stop, row) or _active(station, binding, "OVERLOAD", row)
            )
            blip_now = any(b.active(t) for b in blips)
            seen_start = bool(seen_rows[i].get(station.start)) if i < len(seen_rows) else False
            start_now = bool(row.get(station.start)) or (seen_start and not prev_seen_start)
            prev_seen_start = seen_start
            since_start = start_now or (since_start and not stop_now and not blip_now)
            for o in runs:
                if row.get(o) and not prev.get(o) and not since_start:
                    cause = "a stuck START input" if station.start in faulty else "no START press"
                    sev = "WARNING" if station.start in faulty else "ERROR"
                    add(
                        "unexpected_start",
                        o,
                        t,
                        f"{o} started at {t / 1000:.2f} s with {cause} since the last stop/e-stop/power loss",
                        sev,
                    )
        prev = row
    return out


# ---------------------------------------------------------------- campaign
HINTS = {
    ("break", "estop"): (
        "The E-STOP input is wired normally-open (TRUE = pressed), so a broken wire silently disables it. "
        "Use a normally-closed contact (e.g. E_STOP_OK, TRUE = healthy) so a broken wire stops the machine, "
        "and keep a hardwired safety relay in the E-STOP circuit."
    ),
    ("stuck", "unexpected_start"): (
        "A held or stuck START button restarts the machine as soon as the stop condition clears. Start on the "
        "rising edge of START (R_TRIG) so a restart always needs a fresh, deliberate press."
    ),
    ("blip", "unexpected_start"): (
        "After a power loss the machine started without a START press. Initialise run latches to FALSE and do "
        "not put them in RETAIN memory."
    ),
    ("jitter", "interlock"): (
        "Interlocked outputs overlap when the scan time varies. Make every interlocked output include "
        "'AND NOT <other>' and use a dead-time TON before switching over."
    ),
    ("*", "hazard"): (
        "A single sensor fault leads to a physical hazard. Add an independent protection (for example the "
        "high-high switch, a watchdog timer on expected sensor changes, or a plausibility check between sensors)."
    ),
    ("*", "estop"): (
        "An actuator stays energised during E-STOP. E-STOP must override all logic: put it last and unconditional."
    ),
    ("*", "interlock"): (
        "Interlocked outputs overlap; each output of an interlocked pair must include AND NOT the other."
    ),
    ("*", "unexpected_start"): (
        "The machine started without a START press. Make sure every path that sets the run latch requires START, "
        "and that sensor-driven automatic restarts are only allowed after START."
    ),
    ("*", "runtime"): (
        "The program crashed under this fault; guard divisions and array indexes against bad sensor values."
    ),
}


def hint_for(fault_kind: str, oracle: str) -> str:
    if fault_kind == "break" and oracle in ("estop", "unexpected_start"):
        return HINTS[("break", "estop")]
    return HINTS.get((fault_kind, oracle)) or HINTS.get(("*", oracle), "")


def run_campaign(
    program: A.Program,
    station: Any,
    faults: Sequence[Fault] | None = None,
    scenarios: Sequence[str] | None = None,
    fuzz: int = 0,
    seed: int = 0,
    task: str = "",
    max_seconds: float = 120.0,
) -> ChaosReport:
    """Run every scenario with every fault (plus optional random multi-fault fuzzing)."""
    started = time.monotonic()
    binding = station.bind(program)
    scen = [s for s in station.scenarios(program, binding, task) if not scenarios or s.name in scenarios]
    if not scen:
        raise ValueError(
            f"station '{station.id}' has no scenarios for this program"
            + (f" matching {', '.join(scenarios)}" if scenarios else "")
        )
    catalog = list(faults) if faults is not None else default_faults(station, binding)
    baseline = [run_with_faults(program, station, s, (), binding, seed=seed) for s in scen]
    base_failed = {r.scenario: set(r.failed_checks) for r in baseline}
    base_viol = {r.scenario: {v.key for v in r.violations} for r in baseline}
    base_alarm = {r.scenario: r.alarm_raised for r in baseline}
    summaries = [FaultSummary(f) for f in catalog]
    findings: list[Finding] = []
    seen_findings: set[tuple] = set()
    runs = 0

    def record(results: RunResult, faults_used: list[Fault], summary: FaultSummary | None) -> bool:
        new = [v for v in results.violations if v.key not in base_viol[results.scenario]]
        unsafe = any(v.severity == "ERROR" for v in new)
        if summary is not None:
            summary.runs += 1
            summary.unsafe_runs += int(unsafe)
            summary.warnings += int(any(v.severity == "WARNING" for v in new))
            summary.degraded_runs += int(bool(set(results.failed_checks) - base_failed[results.scenario]))
            summary.detected_runs += int(results.alarm_raised and not base_alarm[results.scenario])
        label = " + ".join(f.label for f in faults_used)
        for v in new:
            key = (" + ".join(f"{f.kind}:{f.signal}" for f in faults_used), *v.key)
            if key in seen_findings:
                continue
            seen_findings.add(key)
            kind = faults_used[0].kind if len(faults_used) == 1 else "*"
            findings.append(
                Finding(label, results.scenario, v.severity, v.oracle, v.message, hint_for(kind, v.oracle), faults_used)
            )
        return unsafe

    for summary in summaries:
        for s in scen:
            if time.monotonic() - started > max_seconds:
                break
            r = run_with_faults(program, station, s, [summary.fault], binding, seed=seed)
            runs += 1
            record(r, [r.faults[0]], summary)

    fuzz_runs = fuzz_unsafe = 0
    rng = random.Random(seed)
    for _ in range(fuzz):
        if time.monotonic() - started > max_seconds:
            break
        s = rng.choice(scen)
        k = rng.randint(1, min(3, len(catalog)))
        picked = []
        for f in rng.sample(catalog, k):
            start = rng.randrange(0, max(10, s.duration_ms), 10)
            end = None if rng.random() < 0.5 else start + rng.randrange(10, max(20, s.duration_ms // 2), 10)
            if f.kind == "blip":
                end = start + rng.choice((50, 200, 1000))
            picked.append(Fault(f.kind, f.signal, f.value, start, end, seed=rng.randrange(1 << 30)))
        r = run_with_faults(program, station, s, picked, binding, seed=seed)
        fuzz_runs += 1
        runs += 1
        if any(v.severity == "ERROR" for v in r.violations if v.key not in base_viol[s.name]):
            fuzz_unsafe += 1
            minimal = minimize(program, station, s, picked, binding, base_viol[s.name], seed)
            r2 = run_with_faults(program, station, s, minimal, binding, seed=seed)
            record(r2, r2.faults, None)
    return ChaosReport(
        program.name,
        station.id,
        baseline,
        summaries,
        findings,
        runs,
        time.monotonic() - started,
        seed,
        fuzz_runs,
        fuzz_unsafe,
    )


def minimize(
    program: A.Program,
    station: Any,
    scenario: Scenario,
    faults: list[Fault],
    binding: Any,
    base: set,
    seed: int = 0,
) -> list[Fault]:
    """Greedy delta-debugging: drop faults while the run stays unsafe."""

    def unsafe(fs: list[Fault]) -> bool:
        r = run_with_faults(program, station, scenario, fs, binding, seed=seed)
        return any(v.severity == "ERROR" for v in r.violations if v.key not in base)

    current = list(faults)
    changed = True
    while changed and len(current) > 1:
        changed = False
        for i in range(len(current)):
            trial = current[:i] + current[i + 1 :]
            if trial and unsafe(trial):
                current = trial
                changed = True
                break
    return current
