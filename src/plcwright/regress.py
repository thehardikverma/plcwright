"""Regression scenarios: turn every bug the checker or the chaos lab finds into a permanent test.

``plcwright prove/why/diff-prove/chaos --save-scenario DIR`` writes one JSON file per
finding; ``plcwright regress PROGRAM.st DIR`` replays them all on the real timed
interpreter and prints PASS/FAIL per file (exit code 1 on any failure), so a bug
that was fixed once can never silently come back.

Two kinds of scenario (``"format": "plcwright-regression/1"``):

* ``inputs`` - a timed input schedule (``[{"at_ms": 10, "set": {"START_PB": true}}, ...]``)
  plus what must happen: ``expect`` (properties that must hold after every scan),
  ``expect_reach`` (a condition that must become TRUE) and/or ``expect_outputs``
  (exact output values at given times, pinned from a reviewed program version);
* ``chaos`` - a station scenario re-run with the same injected faults; it fails when
  a safety rule breaks under the faults that did not already break without them (or the
  warning that was saved, e.g. a restart on a stuck START, comes back).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .formal.checker import Step, _env, _outputs, apply_initial
from .formal.props import Evaluator, Property, PropertyError, check_names, parse_property
from .st import ast as A
from .st import parse
from .st.interpreter import Interpreter, STRuntimeError

FORMAT = "plcwright-regression/1"


class RegressionError(ValueError):
    """A scenario file cannot be read."""


def slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return (s or "scenario")[:60]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def schedule_from_steps(steps: Sequence[Step], scan_ms: int) -> tuple[list[dict], int]:
    """Input segments (only the scans where an input changes) and the total duration."""
    segments: list[dict] = []
    last: dict = {}
    t = 0
    for i, s in enumerate(steps):
        t = s.t_ms if s.t_ms is not None else (i + 1) * scan_ms
        changed = {k: v for k, v in s.inputs.items() if i == 0 or last.get(k) != v}
        if changed:
            segments.append({"at_ms": t, "set": changed})
        last = dict(s.inputs)
    return segments, t


def inputs_scenario(
    name: str,
    origin: str,
    program: str,
    steps: Sequence[Step],
    scan_ms: int,
    *,
    initial: dict | None = None,
    expect: Sequence[str] = (),
    expect_reach: str | None = None,
    expect_outputs: list[dict] | None = None,
    note: str = "",
) -> dict:
    segments, duration = schedule_from_steps(steps, scan_ms)
    scn: dict[str, Any] = {
        "format": FORMAT,
        "kind": "inputs",
        "name": name,
        "origin": origin,
        "program": program,
        "created": _now(),
        "scan_ms": scan_ms,
        "duration_ms": duration,
        "initial": dict(initial or {}),
        "inputs": segments,
    }
    if expect:
        scn["expect"] = list(expect)
    if expect_reach:
        scn["expect_reach"] = expect_reach
    if expect_outputs:
        scn["expect_outputs"] = expect_outputs
    if note:
        scn["note"] = note
    return scn


def golden_outputs(steps: Sequence[Step], scan_ms: int, prefix: str = "") -> list[dict]:
    """Output values at every scan where one changes (and at the last scan), optionally from one side of a pair."""
    out: list[dict] = []
    last: dict | None = None
    for i, s in enumerate(steps):
        t = s.t_ms if s.t_ms is not None else (i + 1) * scan_ms
        vals = {k[len(prefix) :]: v for k, v in s.outputs.items() if k.startswith(prefix)}
        if vals != last or i == len(steps) - 1:
            out.append({"at_ms": t, "outputs": vals})
        last = vals
    return out


def chaos_scenario(
    name: str, program: str, station: str, scenario: str, faults: Iterable[Any], seed: int, why: str
) -> dict:
    return {
        "format": FORMAT,
        "kind": "chaos",
        "name": name,
        "origin": "chaos",
        "program": program,
        "created": _now(),
        "station": station,
        "scenario": scenario,
        "faults": [{"spec": f.spec, "seed": f.seed} for f in faults],
        "seed": seed,
        "note": why,
    }


def save(scn: dict, directory: str | Path) -> Path:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    base = slug(f"{scn['program']}_{scn['name']}")
    path = d / f"{base}.json"
    n = 2
    while path.exists():
        path = d / f"{base}_{n}.json"
        n += 1
    path.write_text(json.dumps(scn, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def load(path: str | Path) -> dict:
    try:
        scn = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise RegressionError(f"{path}: {e}") from None
    if not isinstance(scn, dict) or scn.get("format") != FORMAT:
        raise RegressionError(f"{path}: not a {FORMAT} file")
    if scn.get("kind") not in ("inputs", "chaos"):
        raise RegressionError(f"{path}: unknown scenario kind {scn.get('kind')!r}")
    return scn


def collect(paths: Sequence[str | Path]) -> list[Path]:
    out: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted(p.glob("*.json"))
        elif p.is_file():
            out.append(p)
        else:
            raise RegressionError(f"{p}: no such file or directory")
    return out


@dataclass
class RegressResult:
    path: str
    name: str
    kind: str
    passed: bool
    message: str
    at_ms: int | None = None

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "name": self.name,
            "kind": self.kind,
            "passed": self.passed,
            "message": self.message,
            "at_ms": self.at_ms,
        }


def run_inputs(program: A.Program, scn: dict) -> tuple[bool, str, int | None]:
    scan_ms = int(scn.get("scan_ms", 10))
    if scan_ms <= 0:
        raise RegressionError("scan_ms must be positive")
    duration = int(scn.get("duration_ms", 0))
    input_names = {d.name for d in program.decls if d.section in ("VAR_INPUT", "VAR_IN_OUT")}
    try:
        expect: list[Property] = [parse_property(t, origin="regression") for t in scn.get("expect", [])]
        goal = parse_property(scn["expect_reach"], origin="regression") if scn.get("expect_reach") else None
        for p in [*expect, *([goal] if goal else [])]:
            check_names(p, program)
    except PropertyError as e:
        return False, f"cannot check this program: {e}", None
    segments = sorted(scn.get("inputs", []), key=lambda s: s["at_ms"])
    for seg in segments:
        for k in seg["set"]:
            if k.upper() not in input_names:
                return False, f"input {k} is not an input of {program.name} (renamed?)", None
    golden = sorted(scn.get("expect_outputs", []), key=lambda g: g["at_ms"])
    interp = Interpreter(program)
    try:
        apply_initial(program, interp, scn.get("initial"))
    except ValueError as e:
        return False, str(e), None
    mon: dict = {}
    prev = _env(interp.vars)
    reached = goal is None
    si = gi = 0
    t = scan_ms
    while t <= duration:
        while si < len(segments) and segments[si]["at_ms"] <= t:
            for k, v in segments[si]["set"].items():
                interp.set(k.upper(), v)
            si += 1
        try:
            interp.scan(t)
        except STRuntimeError as e:
            return False, f"runtime error at t = {t} ms: {e}", t
        cur = _env(interp.vars)
        ev = Evaluator(cur, prev, mon, scan_ms)
        for p in expect:
            if not bool(ev.eval(p.expr)):
                return False, f"'{p.text}' broken at t = {t} ms", t
        if goal is not None and not reached and bool(ev.eval(goal.expr)):
            reached = True
        mon = ev.new_monitors
        while gi < len(golden) and golden[gi]["at_ms"] <= t:
            if golden[gi]["at_ms"] == t:
                outs = _outputs(program, interp)
                bad = {k: (v, outs.get(k)) for k, v in golden[gi]["outputs"].items() if outs.get(k) != v}
                if bad:
                    diff = ", ".join(f"{k} = {got} (expected {want})" for k, (want, got) in bad.items())
                    return False, f"outputs differ at t = {t} ms: {diff}", t
            gi += 1
        prev = cur
        t += scan_ms
    if not reached:
        return False, f"'{scn['expect_reach']}' never became TRUE within {duration} ms", None
    checks = []
    if expect:
        checks.append(f"{len(expect)} property(ies) held")
    if goal is not None:
        checks.append(f"'{goal.text}' reached")
    if golden:
        checks.append(f"{len(golden)} pinned output snapshot(s) matched")
    return True, "; ".join(checks) or "ran without error", None


def run_chaos(program: A.Program, scn: dict) -> tuple[bool, str, int | None]:
    from .chaos import parse_fault, run_with_faults
    from .stations import STATIONS

    st = STATIONS.get(scn.get("station", ""))
    if st is None:
        raise RegressionError(f"unknown station {scn.get('station')!r}")
    binding = st.bind(program)
    scen = [s for s in st.scenarios(program, binding, "") if s.name == scn.get("scenario")]
    if not scen:
        return False, f"station {st.id} has no scenario {scn.get('scenario')!r} for this program", None
    faults = []
    for f in scn.get("faults", []):
        fault = parse_fault(f["spec"])
        fault.seed = int(f.get("seed", 0))
        if fault.signal and fault.signal not in binding.mapped:
            return False, f"fault {f['spec']}: {fault.signal} is not bound in this program", None
        faults.append(fault)
    seed = int(scn.get("seed", 0))
    base = run_with_faults(program, st, scen[0], (), binding, seed=seed)
    known = {v.key for v in base.violations}
    r = run_with_faults(program, st, scen[0], faults, binding, seed=seed)
    watch = scn.get("oracle")
    new = [v for v in r.violations if v.key not in known and (v.severity == "ERROR" or v.oracle == watch)]
    if new:
        return False, new[0].message, new[0].t_ms
    unsafe = [v for v in base.violations if v.severity == "ERROR"]
    if unsafe:
        return False, f"unsafe even without the faults: {unsafe[0].message}", None
    return True, f"safe under {' + '.join(f['spec'] for f in scn.get('faults', []))}", None


def run_scenario(program: A.Program, scn: dict, path: str = "") -> RegressResult:
    kind = scn.get("kind", "?")
    try:
        if kind == "chaos":
            ok, msg, at = run_chaos(program, scn)
        else:
            ok, msg, at = run_inputs(program, scn)
    except RegressionError as e:
        ok, msg, at = False, str(e), None
    return RegressResult(path, scn.get("name", Path(path).stem), kind, ok, msg, at)


def regress(code: str, paths: Sequence[str | Path]) -> list[RegressResult]:
    """Replay every scenario file (or directory of them) on `code`."""
    program = parse(code)
    out = []
    for p in collect(paths):
        try:
            scn = load(p)
        except RegressionError as e:
            out.append(RegressResult(str(p), p.stem, "?", False, str(e)))
            continue
        out.append(run_scenario(program, scn, str(p)))
    return out


# ---------------------------------------------------------------- building scenarios from findings
def _timed_steps(steps: Sequence[Step], replay: Sequence[Step], mode: str) -> list[Step] | None:
    """The concrete scans to save: the timed replay, or the trace itself when it needs no timer luck."""
    if replay:
        return list(replay)
    if mode == "exact" or not any(s.timer_events for s in steps):
        return list(steps)
    return None  # depends on timer outcomes the real timers never produced


def from_check(res: Any) -> tuple[list[dict], list[str]]:
    """Scenarios for every violated property of a :class:`~plcwright.formal.CheckResult`."""
    out, skipped = [], []
    for r in res.results:
        if r.status not in ("violated", "error"):
            continue
        steps = _timed_steps(r.counterexample, r.replay, res.mode)
        if steps is None:
            skipped.append(f"{r.prop.name}: counterexample not reproduced with real timers, not saved")
            continue
        expect = [r.prop.text] if r.status == "violated" else []
        out.append(
            inputs_scenario(
                r.prop.name,
                f"prove ({r.prop.origin})",
                res.program,
                steps,
                res.scan_ms,
                initial=res.initial,
                expect=expect,
                note=r.detail,
            )
        )
    return out, skipped


def from_why(w: Any) -> tuple[list[dict], list[str]]:
    if w.verdict != "reachable":
        return [], [f"{w.target}: {w.verdict}, nothing to save"]
    steps = _timed_steps(w.witness, w.replay, w.mode)
    if steps is None:
        return [], [f"{w.target}: witness not reproduced with real timers, not saved"]
    scn = inputs_scenario(
        f"reach {w.target}",
        "why",
        w.program,
        steps,
        w.scan_ms,
        initial=w.initial,
        expect_reach=w.target,
        note=f"shortest way to make {w.target} TRUE",
    )
    return [scn], []


def from_diff(d: Any) -> tuple[list[dict], list[str]]:
    """Pin the NEW program's behaviour along every input sequence where it differs from the OLD one."""
    out, skipped = [], []
    for x in d.differences:
        if not x.output:
            continue
        steps = _timed_steps(x.trace, x.replay, d.mode)
        if steps is None:
            skipped.append(f"{x.output}: difference not reproduced with real timers, not saved")
            continue
        out.append(
            inputs_scenario(
                f"diff {x.output}",
                f"diff-prove {d.old} -> {d.new}",
                d.new,
                steps,
                d.scan_ms,
                expect_outputs=golden_outputs(steps, d.scan_ms, "NEW."),
                note=f"{x.output} behaves differently in {d.new} than in {d.old}; this pins the new behaviour",
            )
        )
    return out, skipped


def from_chaos(rep: Any) -> tuple[list[dict], list[str]]:
    out = []
    for f in rep.findings:
        name = f"{f.oracle} {f.fault} {f.scenario}"
        scn = chaos_scenario(name, rep.program, rep.station, f.scenario, f.faults, rep.seed, f.message)
        scn["oracle"] = f.oracle
        scn["severity"] = f.severity
        out.append(scn)
    return out, []
