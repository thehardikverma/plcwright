"""End-to-end pipeline: task -> ST code -> compile -> safety lint -> simulation.

Every stage is a plain function, so later stages of the project (ROS 2 cell,
self-fixing loop, real hardware) can reuse them independently."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .compiler import CompileResult, compile_check
from .examples import best_match
from .llm import (
    PRICING_DISCLAIMER,
    Completion,
    LLMError,
    ProviderConfig,
    Usage,
    estimate_cost,
    extract_code,
    generate,
)
from .llm.prompts import build_messages, repair_messages
from .safety import Finding, lint
from .sim import ScenarioResult, simulate
from .st import STSyntaxError, parse
from .stations import Station, get_station, station_for_program, station_for_task

# chat(chain, messages, on_token=..., on_event=...) -> Completion (or plain text, handy in tests)
ChatFn = Callable[..., "Completion | str"]
EventFn = Callable[[dict[str, Any]], None]


class UsageLog:
    """Collects token usage and estimated cost over every model call of one run."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.failed: list[dict[str, Any]] = []

    def add(self, c: Completion) -> None:
        cost = estimate_cost(c.provider, c.model, c.usage)
        self.calls.append(
            {
                "provider": c.provider,
                "model": c.model,
                "input_tokens": c.usage.input_tokens,
                "output_tokens": c.usage.output_tokens,
                "reasoning_tokens": c.usage.reasoning_tokens,
                "cost_usd": cost,
                "latency_ms": c.latency_ms,
                "retries": c.retries,
            }
        )
        self.failed += c.failed

    def to_dict(self) -> dict[str, Any]:
        total = Usage()
        costs = [c["cost_usd"] for c in self.calls]
        for c in self.calls:
            total.add(Usage(c["input_tokens"], c["output_tokens"], c["reasoning_tokens"]))
        known = [x for x in costs if x is not None]
        return {
            "calls": len(self.calls),
            "input_tokens": total.input_tokens,
            "output_tokens": total.output_tokens,
            "reasoning_tokens": total.reasoning_tokens,
            "total_tokens": total.total_tokens,
            "cost_usd": sum(known) if known and len(known) == len(costs) else None,
            "cost_is_estimate": True,
            "cost_note": PRICING_DISCLAIMER,
            "per_call": self.calls,
            "fallbacks": self.failed,
        }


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
    usage: dict = field(default_factory=dict)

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
            "usage": self.usage,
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
    fallbacks: Sequence[ProviderConfig] = (),
    on_event: EventFn | None = None,
    stream_tokens: bool | None = None,
) -> PipelineResult:
    """Run the full pipeline. If `code` is given it is verified as-is (no LLM).

    ``fallbacks`` are backup providers tried (in order) if the main one fails.
    ``on_event`` receives progress events, including streamed ``token`` events
    (set ``stream_tokens=False`` to get progress events without streaming)."""
    t0 = time.monotonic()
    cfg = cfg or ProviderConfig("offline")
    st = resolve_station(station, task, code)
    notes: list[str] = []
    attempts: list[Attempt] = []
    usage = UsageLog()
    chain = [cfg, *fallbacks]

    def emit(ev: dict[str, Any]) -> None:
        if on_event:
            on_event(ev)

    def ask(messages: list[dict]) -> str:
        """One model call (with retries and fallbacks); returns the reply text."""
        want_stream = on_event is not None if stream_tokens is None else stream_tokens
        on_token = (lambda t: emit({"type": "token", "text": t})) if want_stream else None
        out = chat(chain, messages, on_token=on_token, on_event=emit)
        comp = out if isinstance(out, Completion) else Completion(str(out))
        usage.add(comp)
        for f in comp.failed:
            notes.append(f"{f['provider']} failed ({f['kind']}); used {comp.provider} instead.")
        return comp.text

    def finish(result: PipelineResult) -> PipelineResult:
        result.usage = usage.to_dict()
        result.elapsed_ms = int((time.monotonic() - t0) * 1000)
        emit({"type": "stage", "stage": "done"})
        return result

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
        emit({"type": "stage", "stage": "generate"})
        msgs = build_messages(task, st)
        reply = ""
        try:
            reply = ask(msgs)
            code = extract_code(reply)
        except LLMError as e:
            if not reply or max_repairs < 1:
                comp = CompileResult(False, "none", [], "")
                return finish(PipelineResult(task, st, cfg.public(), "", "llm", comp, error=str(e), notes=notes))
            # The model answered, but without a usable program: ask once for just the code.
            emit({"type": "reset"})
            try:
                code = extract_code(ask(reply_without_code(msgs, reply, str(e))))
                max_repairs -= 1
                notes.append("The first reply had no complete program; asked the model again.")
            except LLMError as e2:
                comp = CompileResult(False, "none", [], "")
                return finish(PipelineResult(task, st, cfg.public(), "", "llm", comp, error=str(e2), notes=notes))
        source = "llm"

    if source == "llm" and (not station or station == "auto"):
        st = _better_station(code, st)
    emit({"type": "stage", "stage": "verify"})
    comp, findings, scenarios, err = verify(code, st, task, use_matiec)
    # Self-repair loop (seed of stage 3): feed problems back to the model.
    n = 0
    while source == "llm" and n < max_repairs:
        problems = problems_for_repair(comp, findings, scenarios)
        if not problems:
            break
        attempts.append(Attempt(n + 1, code, problems))
        emit({"type": "stage", "stage": "repair", "round": n + 1, "problems": len(problems)})
        emit({"type": "reset"})
        try:
            new_code = extract_code(ask(repair_messages(task, st, code, problems)))
        except LLMError as e:
            notes.append(f"repair attempt {n + 1} failed: {e}")
            break
        n += 1
        code = new_code
        if not station or station == "auto":
            st = _better_station(code, st)
        emit({"type": "stage", "stage": "verify"})
        comp, findings, scenarios, err = verify(code, st, task, use_matiec)
    if comp.ok and err is None and not scenarios:
        notes.append(
            f"No simulation scenario matched this program's I/O on the {st.title} station. "
            "Use the station's I/O names (see its I/O contract) so the program can be tested."
        )
    if attempts:
        notes.append(f"The model's first answer had problems; ran {n} automatic repair round(s).")

    used = [c for c in usage.calls if c["provider"] != cfg.provider]
    public = cfg.public()
    if used:  # a fallback answered: report who really did the work
        public = {**public, "provider": used[-1]["provider"], "model": used[-1]["model"]}
    return finish(PipelineResult(task, st, public, code, source, comp, findings, scenarios, attempts, err, notes))


def reply_without_code(msgs: list[dict], reply: str, why: str) -> list[dict]:
    """Follow-up messages used when a reply contained no complete PROGRAM."""
    return [
        *msgs,
        {"role": "assistant", "content": reply[:4000]},
        {
            "role": "user",
            "content": f"That reply was unusable: {why}. Reply again with ONLY one complete PROGRAM ... END_PROGRAM "
            "in a single ```iecst code block. Keep it compact.",
        },
    ]


def describe_result(r: PipelineResult) -> dict[str, Any]:
    return r.to_dict()
