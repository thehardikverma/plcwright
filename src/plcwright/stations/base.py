"""Station profiles: the I/O contract, safety metadata, plant model and test
scenarios for one kind of machine (conveyor, tank, traffic light, ...)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..sim.core import Scenario
from ..st import ast as A
from ..st.interpreter import Interpreter


@dataclass
class Signal:
    name: str
    type: str  # BOOL, INT, REAL
    description: str
    aliases: tuple = ()
    inverted_aliases: tuple = ()  # names whose logic is inverted (e.g. E_STOP_OK)
    operator: bool = False  # driven by the operator (buttons) rather than the plant
    default: Any = False

    def st_type(self) -> str:
        return self.type


@dataclass
class Binding:
    """How station signals map onto the variables of one program."""

    mapped: dict = field(default_factory=dict)  # station signal -> program var
    inverted: set = field(default_factory=set)  # station signals bound inverted
    unknown_inputs: list = field(default_factory=list)  # program inputs the station doesn't drive
    unknown_outputs: list = field(default_factory=list)

    def var(self, signal: str) -> str | None:
        return self.mapped.get(signal)

    def write_inputs(self, interp: Interpreter, values: dict) -> None:
        for sig, val in values.items():
            var = self.mapped.get(sig)
            if var is None:
                continue
            if sig in self.inverted:
                val = not val
            interp.set(var, val)

    def read_outputs(self, interp: Interpreter, station: Station) -> dict:
        out = {}
        for s in station.outputs:
            var = self.mapped.get(s.name)
            if var is not None:
                out[s.name] = interp.get(var)
        return out


class Plant:
    """Physical model of the machine. Subclasses implement the physics."""

    def reset(self, **kwargs: Any) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def sensors(self) -> dict:  # pragma: no cover - abstract
        raise NotImplementedError

    def step(self, outputs: dict, dt_ms: int) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def state(self) -> dict:
        return {}

    def event(self, name: str, **kwargs: Any) -> str:
        raise ValueError(f"unknown plant event {name}")


class Station:
    id = "base"
    title = "Station"
    summary = ""
    keywords: tuple = ()
    inputs: list[Signal] = []
    outputs: list[Signal] = []
    estop: str | None = "E_STOP"
    start: str | None = "START_PB"
    stop: str | None = "STOP_PB"
    safe_outputs: tuple = ()  # actuators that must be OFF when E_STOP is active
    startup_off: tuple | None = None  # outputs that must be OFF at power-up (default: safe_outputs)
    run_outputs: tuple = ()  # outputs that START should turn on (stop-dominance probe)
    interlocks: tuple = ()  # pairs of outputs that must never be ON together
    prompt_notes: str = ""
    auto_resume: bool = False  # True: normal operation resumes by itself when the fault clears (no START needed)

    # -- I/O ----------------------------------------------------------------
    def signal(self, name: str) -> Signal | None:
        for s in self.inputs + self.outputs:
            if s.name == name:
                return s
        return None

    def bind(self, program: A.Program) -> Binding:
        b = Binding()
        prog_inputs = {d.name for d in program.decls if d.section == "VAR_INPUT"}
        prog_outputs = {d.name for d in program.decls if d.section in ("VAR_OUTPUT", "VAR")}
        used_in, used_out = set(), set()
        for sig in self.inputs:
            for cand in (sig.name,) + tuple(sig.aliases):
                if cand in prog_inputs:
                    b.mapped[sig.name] = cand
                    used_in.add(cand)
                    break
            else:
                for cand in sig.inverted_aliases:
                    if cand in prog_inputs:
                        b.mapped[sig.name] = cand
                        b.inverted.add(sig.name)
                        used_in.add(cand)
                        break
        out_decls = {d.name for d in program.decls if d.section == "VAR_OUTPUT"}
        for sig in self.outputs:
            for cand in (sig.name,) + tuple(sig.aliases):
                if cand in out_decls or (cand in prog_outputs and cand == sig.name):
                    b.mapped[sig.name] = cand
                    used_out.add(cand)
                    break
        b.unknown_inputs = sorted(prog_inputs - used_in)
        b.unknown_outputs = sorted(out_decls - used_out)
        return b

    def match_score(self, program: A.Program) -> float:
        b = self.bind(program)
        mine = {s.name for s in self.inputs + self.outputs}
        hits = len([k for k in b.mapped if k in mine])
        total = len([d for d in program.decls if d.section in ("VAR_INPUT", "VAR_OUTPUT")]) or 1
        return hits / total + 0.01 * hits

    def task_score(self, task: str) -> int:
        """Count keyword hits as whole words (plus common suffixes): 'star' must not match 'start'."""
        t = (task or "").lower()
        return sum(1 for k in self.keywords if re.search(rf"\b{re.escape(k)}(?:s|es|ing|er|ers|ed)?\b", t))

    # -- behaviour ----------------------------------------------------------
    def make_plant(self) -> Plant:  # pragma: no cover - abstract
        raise NotImplementedError

    def scenarios(self, program: A.Program, binding: Binding, task: str = "") -> list[Scenario]:
        return []

    def io_table(self) -> str:
        lines = ["VAR_INPUT"]
        for s in self.inputs:
            lines.append(f"    {s.name} : {s.type};  (* {s.description} *)")
        lines.append("END_VAR")
        lines.append("VAR_OUTPUT")
        for s in self.outputs:
            lines.append(f"    {s.name} : {s.type};  (* {s.description} *)")
        lines.append("END_VAR")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "inputs": [{"name": s.name, "type": s.type, "description": s.description} for s in self.inputs],
            "outputs": [{"name": s.name, "type": s.type, "description": s.description} for s in self.outputs],
            "estop": self.estop,
            "safe_outputs": list(self.safe_outputs),
            "interlocks": [list(p) for p in self.interlocks],
        }


# ---------------------------------------------------------------- helpers
_DUR = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s\b|secs?\b|seconds?|min\b|mins?\b|minutes?)", re.I)


def durations_in_text(text: str) -> list[int]:
    out = []
    for m in _DUR.finditer(text or ""):
        v, u = float(m.group(1)), m.group(2).lower()
        mult = 1 if u.startswith("ms") or u.startswith("milli") else 60_000 if u.startswith("min") else 1000
        out.append(int(v * mult))
    return out


def timer_presets(program: A.Program) -> list[tuple[str, int, set]]:
    """[(instance, PT ms, names referenced by IN)] for timer calls with literal PT."""
    types = {d.name: d.type_name for d in program.decls}
    out = []
    for s, _, _ in A.walk_stmts(program.body):
        if isinstance(s, A.FBCall) and types.get(s.instance) in ("TON", "TOF", "TP"):
            pt = s.inputs.get("PT")
            if isinstance(pt, A.Literal) and pt.type == "TIME":
                names = {e.name for e in A.walk_expr(s.inputs.get("IN")) if isinstance(e, A.Name)}
                names |= {e.base for e in A.walk_expr(s.inputs.get("IN")) if isinstance(e, A.Member)}
                out.append((s.instance, int(pt.value), names))
    return out


def uses_fb(program: A.Program, fb_type: str) -> bool:
    return any(d.type_name == fb_type for d in program.decls)


def ints_before(text: str, word: str) -> list[int]:
    return [int(m.group(1)) for m in re.finditer(rf"(\d+)\s+{word}", text or "", re.I)]


def BTN(name: str, desc: str, aliases: tuple = (), inverted: tuple = ()) -> Signal:
    return Signal(name, "BOOL", desc, aliases, inverted, operator=True)


def SENSOR(name: str, desc: str, aliases: tuple = (), type_: str = "BOOL", default: Any = False) -> Signal:
    return Signal(name, type_, desc, aliases, (), operator=False, default=default)


def OUT(name: str, desc: str, aliases: tuple = (), type_: str = "BOOL") -> Signal:
    return Signal(name, type_, desc, aliases)


START = BTN("START_PB", "TRUE while the START push-button is pressed", ("START", "START_BUTTON", "START_BTN"))
STOP = BTN(
    "STOP_PB", "TRUE while the STOP push-button is pressed", ("STOP", "STOP_BUTTON", "STOP_BTN"), ("STOP_NC", "STOP_OK")
)
ESTOP = BTN(
    "E_STOP",
    "TRUE while the emergency stop is active (latched mushroom button)",
    ("ESTOP", "EMERGENCY_STOP", "EM_STOP", "E_STOP_PB", "ESTOP_PB"),
    ("E_STOP_OK", "ESTOP_OK", "ESTOP_NC", "E_STOP_NC", "SAFETY_OK"),
)
RESET = BTN("RESET_PB", "TRUE while the RESET push-button is pressed", ("RESET", "RESET_BUTTON", "ACK_PB"))
