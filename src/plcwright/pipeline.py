"""End-to-end pipeline: task -> ST code -> compile -> safety lint -> simulation.

Every stage is a plain function, so later stages of the project (ROS 2 cell,
self-fixing loop, real hardware) can reuse them independently."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .compiler import CompileResult, compile_check
from .examples import best_match
from .llm import LLMError, ProviderConfig, extract_code, generate
from .llm.prompts import build_messages, repair_messages
from .safety import Finding, lint
from .sim import ScenarioResult, simulate
from .st import STSyntaxError, parse
from .stations import Station, get_station, station_for_program, station_for_task

ChatFn = Callable[[ProviderConfig, list], str]


@dataclass
class Attempt:
    number: int
    code: str
    problems: list


@dataclass
class PipelineResult:
    task: str
    station: Station
    provider: dict
    code: str
    source: str  # "llm", "offline:<example>", "user"
    compile: CompileResult
    findings: list = field(default_factory=list)
    scenarios: list = field(default_factory=list)  # list[ScenarioResult]
    attempts: list = field(default_factory=list)
    error: str | None = None
    notes: list = field(default_factory=list)
    elapsed_ms: int = 0

    @property
    def verdict(self) -> str:
        if self.error or not self.compile.ok:
            return "fail"
        if any(f.severity == "ERROR" for f in self.findings) or any(not s.passed for s in self.scenarios):
            return "fail"
        if any(f.severity == "WARNING" for f in self.findings) or not self.scenarios:
            return "warn"
        return "pass"

    def summary(self) -> dict:
        sev = {k: sum(1 for f in self.findings if f.severity == k) for k in ("ERROR", "WARNING", "INFO")}
        return {
            "verdict": self.verdict,
            "compile_ok": self.compile.ok,
            "findings": sev,
            "scenarios_passed": sum(1 for s in self.scenarios if s.passed),
            "scenarios_total": len(self.scenarios),
        }

    def to_dict(self, include_series: bool = True) -> dict:
        return {
            "task": self.task,
            "station": self.station.to_dict(),
            "provider": self.provider,
            "code": self.code,
            "source": self.source,
            "compile": self.compile.to_dict(),
            "findings": [f.to_dict() for f in self.findings],
            "scenarios": [s.to_dict(include_series) for s in self.scenarios],
            "attempts": [{"number": a.number, "problems": a.problems} for a in self.attempts],
            "error": self.error,
            "notes": self.notes,
            "summary": self.summary(),
            "elapsed_ms": self.elapsed_ms,
        }


def resolve_station(station: str | None, task: str = "", code: str | None = None) -> Station:
    if station and station != "auto":
        return get_station(station)
    if code:
        try:
            return station_for_program(parse(code))
        except STSyntaxError:
            pass
    return station_for_task(task)


def verify(
    code: str, station: Station, task: str = "", use_matiec: bool = True
) -> tuple[CompileResult, list[Finding], list[ScenarioResult], str | None]:
    """Compile-check, lint and simulate one program."""
    comp = compile_check(code, use_matiec=use_matiec)
    try:
        prog = parse(code)
    except STSyntaxError as e:
        return comp, [], [], f"cannot simulate: line {e.line}: {e.msg}"
    if not comp.ok:
        return comp, [], [], "fix the compile errors first - lint and simulation were skipped"
    findings = lint(prog, station)
    try:
        scenarios = simulate(prog, station, task)
    except Exception as e:  # simulator bugs must not take down the UI
        return comp, findings, [], f"simulation failed: {e}"
    return comp, findings, scenarios, None


def _better_station(code: str, current: Station) -> Station:
    """Prefer the station whose I/O contract matches the generated program best."""
    try:
        prog = parse(code)
    except STSyntaxError:
        return current
    best = station_for_program(prog)
    return best if best.match_score(prog) > current.match_score(prog) else current


def problems_for_repair(comp: CompileResult, findings: list[Finding], scenarios: list[ScenarioResult]) -> list[str]:
    out = [f"compile {m.severity} line {m.line}: {m.message}" for m in comp.messages if m.severity == "error"]
    out += [
        f"safety {f.rule} ({f.severity}) lines {f.lines}: {f.message}. Hint: {f.hint}"
        for f in findings
        if f.severity in ("ERROR", "WARNING")
    ]
    if comp.ok and not scenarios:
        out.append("no simulation scenario could run: use exactly the I/O names from the station's I/O contract")
    for s in scenarios:
        if s.error:
            out.append(f"simulation '{s.title}': {s.error}")
        for c in s.checks:
            if not c.passed:
                out.append(f"simulation '{s.title}' failed check '{c.name}': {c.detail}")
    return out


def run(
    task: str,
    cfg: ProviderConfig | None = None,
    station: str | None = None,
    code: str | None = None,
    max_repairs: int = 1,
    use_matiec: bool = True,
    chat: ChatFn = generate,
) -> PipelineResult:
    """Run the full pipeline. If `code` is given it is verified as-is (no LLM)."""
    t0 = time.monotonic()
    cfg = cfg or ProviderConfig("offline")
    st = resolve_station(station, task, code)
    notes: list[str] = []
    attempts: list[Attempt] = []

    if code is not None:
        source = "user"
    elif cfg.provider == "offline":
        ex, score = best_match(task, st.id if station and station != "auto" else None)
        code = ex.code
        st = get_station(ex.station) if not station or station == "auto" else st
        source = f"offline:{ex.id}"
        notes.append(
            f"Offline mode: no LLM was called. Picked the built-in example '{ex.title}' as the closest "
            "match to your task. Add an API key (or use Ollama) to generate code for your exact task."
        )
        if score < 2:
            notes.append("The match is weak - the example may not do exactly what you asked.")
    else:
        try:
            code = extract_code(chat(cfg, build_messages(task, st)))
        except LLMError as e:
            comp = CompileResult(False, "none", [], "")
            return PipelineResult(
                task, st, cfg.public(), "", "llm", comp, error=str(e), elapsed_ms=int((time.monotonic() - t0) * 1000)
            )
        source = "llm"

    if source == "llm" and (not station or station == "auto"):
        st = _better_station(code, st)
    comp, findings, scenarios, err = verify(code, st, task, use_matiec)
    # Self-repair loop (seed of stage 3): feed problems back to the model.
    n = 0
    while source == "llm" and n < max_repairs:
        problems = problems_for_repair(comp, findings, scenarios)
        if not problems:
            break
        attempts.append(Attempt(n + 1, code, problems))
        try:
            new_code = extract_code(chat(cfg, repair_messages(task, st, code, problems)))
        except LLMError as e:
            notes.append(f"repair attempt {n + 1} failed: {e}")
            break
        n += 1
        code = new_code
        if not station or station == "auto":
            st = _better_station(code, st)
        comp, findings, scenarios, err = verify(code, st, task, use_matiec)
    if comp.ok and err is None and not scenarios:
        notes.append(
            f"No simulation scenario matched this program's I/O on the {st.title} station. "
            "Use the station's I/O names (see its I/O contract) so the program can be tested."
        )
    if attempts:
        notes.append(f"The model's first answer had problems; ran {n} automatic repair round(s).")

    return PipelineResult(
        task,
        st,
        cfg.public(),
        code,
        source,
        comp,
        findings,
        scenarios,
        attempts,
        err,
        notes,
        int((time.monotonic() - t0) * 1000),
    )


def describe_result(r: PipelineResult) -> dict[str, Any]:
    return r.to_dict()
