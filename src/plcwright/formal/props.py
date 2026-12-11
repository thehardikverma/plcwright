"""Safety properties: a tiny temporal extension of ST boolean expressions.

A property is an ST expression over the program's variables that must be TRUE
after **every** PLC scan. On top of plain ST it understands:

* ``A -> B`` (or ``A => B``): implication, lowest precedence, right-associative;
* ``PREV(x)``: value of ``x`` after the previous scan (initial value on the first);
* ``RISE(x)`` / ``FALL(x)``: ``x`` changed FALSE->TRUE / TRUE->FALSE in this scan;
* ``EVER(x)``: ``x`` has been TRUE in at least one scan so far (this one included);
* ``SINCE(a, b)``: ``a`` has been TRUE at some scan since ``b`` was last TRUE
  (``a`` and ``b`` in the same scan count as ``a`` happening after ``b``);
* ``HELD(x, ms)``: ``x`` has been TRUE continuously for at least ``ms`` milliseconds
  (0 ms on the scan where it rises, exactly like a TON's elapsed time);
* ``RESPONDS(trigger, response, ms[, abort])``: FALSE once ``trigger`` has risen and
  ``response`` has not been TRUE for more than ``ms`` milliseconds since (``abort``
  cancels a pending trigger). This is the bounded-response pattern "after A, B within T".

The two timed functions need real time, so properties using them are checked with the
exact (fixed scan time) semantics instead of the timing-free abstraction.

Examples::

    E_STOP -> NOT MOTOR
    NOT (STAR_K AND DELTA_K)
    MOTOR -> SINCE(START_PB, E_STOP OR STOP_PB)
    RESPONDS(START_PB AND NOT E_STOP, MOTOR, 100, E_STOP OR STOP_PB)
    HELD(LEVEL_HIGH, T#2s) -> ALARM
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..st import ast as A
from ..st.lexer import STLexError, tokenize
from ..st.parser import Parser, STSyntaxError
from ..st.stdlib import FunctionBlock

HISTORY_FUNCS = ("EVER", "SINCE", "HELD", "RESPONDS")
TIMED_FUNCS = ("HELD", "RESPONDS")
TEMPORAL_FUNCS = ("PREV", "RISE", "FALL", *HISTORY_FUNCS)
_ARITY = {"PREV": (1, 1), "RISE": (1, 1), "FALL": (1, 1), "EVER": (1, 1), "SINCE": (2, 2), "HELD": (2, 2)}
_ARITY["RESPONDS"] = (3, 4)


def monitor_init(call: A.Call) -> Any:
    """Initial monitor value of a history function call (before the first scan)."""
    if call.func == "HELD":
        return -1
    if call.func == "RESPONDS":
        return (False, -1)
    return False


class PropertyError(ValueError):
    """A property could not be parsed or refers to unknown variables."""


@dataclass
class Property:
    name: str
    text: str
    expr: A.Expr
    origin: str = "user"  # "user", "station" or "spec"
    explanation: str = ""
    monitors: list[A.Call] = field(default_factory=list)  # history calls, in evaluation order

    @property
    def timed(self) -> bool:
        return any(c.func in TIMED_FUNCS for c in self.monitors)

    def to_dict(self) -> dict:
        return {"name": self.name, "text": self.text, "origin": self.origin, "explanation": self.explanation}


# ---------------------------------------------------------------- parsing
def _split_implication(text: str) -> tuple[str, str] | None:
    """Split 'A -> B' at the first top-level arrow (outside parentheses)."""
    depth = 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and text[i : i + 2] in ("->", "=>"):
            return text[:i], text[i + 2 :]
    return None


def _parse_expr(text: str) -> A.Expr:
    split = _split_implication(text)
    if split is not None:
        lhs, rhs = split
        if not lhs.strip() or not rhs.strip():
            raise PropertyError(f"incomplete implication in '{text.strip()}'")
        return A.Binary(1, "OR", A.Unary(1, "NOT", _parse_expr(lhs)), _parse_expr(rhs))
    try:
        p = Parser(tokenize(text))
        e = p.parse_expr()
        if not p.at("EOF"):
            raise PropertyError(f"unexpected '{p.tok.value}' in property '{text.strip()}'")
        return e
    except (STSyntaxError, STLexError) as err:
        raise PropertyError(f"cannot parse property '{text.strip()}': {err}") from None


def parse_property(text: str, name: str = "", origin: str = "user", explanation: str = "") -> Property:
    text = text.strip()
    if not text:
        raise PropertyError("empty property")
    expr = _parse_expr(text)
    prop = Property(name or text, text, expr, origin, explanation)
    prop.monitors = [e for e in A.walk_expr(expr) if isinstance(e, A.Call) and e.func in HISTORY_FUNCS]
    for call in A.walk_expr(expr):
        if isinstance(call, A.Call) and call.func in TEMPORAL_FUNCS:
            lo, hi = _ARITY[call.func]
            if not lo <= len(call.args) <= hi or call.named:
                want = str(lo) if lo == hi else f"{lo}-{hi}"
                raise PropertyError(f"{call.func} takes {want} argument(s) in '{text}'")
            if call.func in TIMED_FUNCS:
                dur = call.args[1 if call.func == "HELD" else 2]
                if not (isinstance(dur, A.Literal) and isinstance(dur.value, int) and dur.value >= 0):
                    raise PropertyError(f"{call.func} needs a constant duration (ms or T#..) in '{text}'")
    return prop


def names_in(prop: Property) -> set[str]:
    out = set()
    for e in A.walk_expr(prop.expr):
        if isinstance(e, A.Name):
            out.add(e.name)
        elif isinstance(e, A.Member):
            out.add(e.base)
    return out


def check_names(prop: Property, program: A.Program) -> None:
    declared = {d.name for d in program.decls}
    missing = sorted(names_in(prop) - declared)
    if missing:
        raise PropertyError(f"property '{prop.text}' uses undeclared variable(s): {', '.join(missing)}")


# ---------------------------------------------------------------- evaluation
_CMP: dict[str, Callable[[Any, Any], Any]] = {
    "=": lambda a, b: a == b,
    "<>": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    ">=": lambda a, b: a >= b,
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "AND": lambda a, b: a and b,
    "OR": lambda a, b: a or b,
    "XOR": lambda a, b: bool(a) != bool(b),
}


class Evaluator:
    """Evaluates property expressions given the variables before and after a scan.

    ``monitors`` holds the value of each EVER/SINCE call *before* this scan
    (keyed by ``id(call)``); :meth:`eval` writes the updated values into
    ``new_monitors``.
    """

    def __init__(self, cur: dict, prev: dict, monitors: dict, dt_ms: int = 10):
        self.cur, self.prev, self.monitors = cur, prev, monitors
        self.dt = dt_ms
        self.new_monitors: dict = dict(monitors)

    def value(self, env: dict, e: A.Expr) -> Any:
        if isinstance(e, A.Name):
            v = env[e.name]
            if isinstance(v, FunctionBlock):
                raise PropertyError(f"{e.name} is a function block; use {e.name}.Q")
            return v
        if isinstance(e, A.Member):
            return getattr(env[e.base], e.member)
        raise PropertyError("PREV/RISE/FALL take a variable name")

    def eval(self, e: A.Expr, env: dict | None = None) -> Any:
        env = self.cur if env is None else env
        if isinstance(e, A.Literal):
            return e.value
        if isinstance(e, (A.Name, A.Member)):
            return self.value(env, e)
        if isinstance(e, A.Unary):
            v = self.eval(e.operand, env)
            return (not v) if e.op == "NOT" else -v
        if isinstance(e, A.Binary):
            if e.op == "/":
                r = self.eval(e.right, env)
                return self.eval(e.left, env) / r if r else 0
            if e.op not in _CMP:
                raise PropertyError(f"operator {e.op} is not supported in properties")
            return _CMP[e.op](self.eval(e.left, env), self.eval(e.right, env))
        if isinstance(e, A.Call):
            f = e.func
            if f == "PREV":
                return self.value(self.prev, e.args[0])
            if f in ("RISE", "FALL"):
                now, before = bool(self.value(self.cur, e.args[0])), bool(self.value(self.prev, e.args[0]))
                return (now and not before) if f == "RISE" else (before and not now)
            if f == "EVER":
                v = bool(self.monitors.get(id(e), False)) or bool(self.eval(e.args[0], env))
                self.new_monitors[id(e)] = v
                return v
            if f == "SINCE":
                a, b = bool(self.eval(e.args[0], env)), bool(self.eval(e.args[1], env))
                v = a or (bool(self.monitors.get(id(e), False)) and not b)
                self.new_monitors[id(e)] = v
                return v
            if f == "HELD":
                limit = int(e.args[1].value)
                age = int(self.monitors.get(id(e), -1))
                if bool(self.eval(e.args[0], env)):
                    age = 0 if age < 0 else min(age + self.dt, limit)
                else:
                    age = -1
                self.new_monitors[id(e)] = age
                return age >= limit
            if f == "RESPONDS":
                limit = int(e.args[2].value)
                trig, resp = bool(self.eval(e.args[0], env)), bool(self.eval(e.args[1], env))
                abort = bool(self.eval(e.args[3], env)) if len(e.args) > 3 else False
                prev_trig, age = self.monitors.get(id(e), (False, -1))
                if abort or resp:
                    age = -1
                elif age >= 0:
                    age = min(age + self.dt, limit + self.dt)
                elif trig and not prev_trig:
                    age = 0
                self.new_monitors[id(e)] = (trig, age)
                return age <= limit
            raise PropertyError(f"function {f} is not supported in properties")
        raise PropertyError(f"cannot evaluate {type(e).__name__} in a property")


# ---------------------------------------------------------------- station defaults
def station_properties(program: A.Program, station: Any, binding: Any) -> list[Property]:
    """Derive the standard safety properties from a station's metadata and the program binding."""
    out: list[Property] = []

    def var(sig: str | None) -> str | None:
        return binding.mapped.get(sig) if sig else None

    def active(sig: str | None) -> str | None:
        v = var(sig)
        if v is None:
            return None
        return f"NOT {v}" if sig in binding.inverted else v

    safe = [(s, var(s)) for s in station.safe_outputs if var(s)]
    estop = active(station.estop)
    if estop and safe:
        for sig, v in safe:
            out.append(
                parse_property(
                    f"({estop}) -> NOT {v}",
                    f"{station.estop} de-energises {sig}",
                    "station",
                    f"In every scan where {station.estop} is active, {v} must be OFF.",
                )
            )
    for a, b in station.interlocks:
        va, vb = var(a), var(b)
        if va and vb:
            out.append(
                parse_property(
                    f"NOT ({va} AND {vb})", f"interlock {a}/{b}", "station", f"{va} and {vb} never ON together."
                )
            )
    stop = active(station.stop)
    start = active(station.start)
    runs = [(s, var(s)) for s in station.run_outputs if var(s)]
    if stop:
        for sig, v in runs:
            out.append(
                parse_property(
                    f"({stop}) -> NOT {v}",
                    f"STOP dominates {sig}",
                    "station",
                    f"While {station.stop} is pressed {v} must be OFF, even if START is pressed too.",
                )
            )
    if start and not station.auto_resume:
        resets = [x for x in (estop, stop) if x]
        for extra in ("OVERLOAD",):
            x = active(extra)
            if x and station.signal(extra) is not None:
                resets.append(x)
        cause = " OR ".join(f"({r})" for r in resets) if resets else "FALSE"
        for sig, v in runs:
            out.append(
                parse_property(
                    f"{v} -> SINCE({start}, {cause})",
                    f"no unexpected start of {sig}",
                    "station",
                    f"{v} may only be ON if START was pressed after power-up and after the last "
                    "stop/e-stop/trip; a released E-STOP must never restart the machine by itself.",
                )
            )
    startup = station.startup_off if station.startup_off is not None else ()
    if station.auto_resume and station.estop and estop:
        for s in startup:
            v = var(s)
            if v:
                out.append(
                    parse_property(
                        f"{v} -> EVER(NOT ({estop}))",
                        f"{s} not ON while faulted from power-up",
                        "station",
                        f"{v} must not come on before the controller has seen a healthy state.",
                    )
                )
    return out


# Physical relations between station inputs that the plant guarantees. They
# keep the checker from reporting input combinations that cannot happen
# (e.g. the high-high switch ON while the high switch is OFF).
STATION_ASSUMPTIONS: dict[str, list[tuple[str, str]]] = {
    "tank": [("LEVEL_HH", "LEVEL_HIGH"), ("LEVEL_HIGH", "LEVEL_LOW")],
    "conveyor": [("TALL_SENSOR", "BOX_SENSOR")],
}


def station_assumptions(station: Any, binding: Any) -> list[Property]:
    out = []
    for a, b in STATION_ASSUMPTIONS.get(getattr(station, "id", ""), []):
        va, vb = binding.mapped.get(a), binding.mapped.get(b)
        if va and vb and a not in binding.inverted and b not in binding.inverted:
            out.append(parse_property(f"{va} -> {vb}", f"plant: {a} implies {b}", "station"))
    return out


# ---------------------------------------------------------------- plain-English specs
_SIG = r"([A-Za-z_][A-Za-z0-9_.]*)"
_ON = r"(?:on|true|active|energi[sz]ed|running|pressed|set)"
_OFF = r"(?:off|false|inactive|de-?energi[sz]ed|stopped|released|reset)"
_NOUNS = (
    "motor|pump|valve|sensor|signal|output|input|button|push-button|contactor|lamp|light|switch|relay|gate|"
    "diverter|conveyor|belt|fan|heater|alarm|horn|actuator|cylinder|solenoid"
)
_PATTERNS: list[tuple[re.Pattern, Callable[[re.Match], str]]] = [
    (
        re.compile(rf"^{_SIG} and {_SIG} (?:must|should|may) never be {_ON} (?:together|at the same time)$", re.I),
        lambda m: f"NOT ({m[1]} AND {m[2]})",
    ),
    (
        re.compile(rf"^(?:never|no) {_SIG} (?:and|with) {_SIG}(?: together)?$", re.I),
        lambda m: f"NOT ({m[1]} AND {m[2]})",
    ),
    (
        re.compile(
            rf"^(?:when|while|whenever|if) {_SIG} is {_ON},? {_SIG} (?:must|should|shall) (?:be|turn|go|stay) {_OFF}"
            r"(?: (?:immediately|within one scan|in the same scan))?$",
            re.I,
        ),
        lambda m: f"{m[1]} -> NOT {m[2]}",
    ),
    (
        re.compile(
            rf"^(?:when|while|whenever|if) {_SIG} is {_OFF},? {_SIG} (?:must|should|shall) (?:be|turn|go|stay) {_OFF}$",
            re.I,
        ),
        lambda m: f"NOT {m[1]} -> NOT {m[2]}",
    ),
    (
        re.compile(
            rf"^{_SIG} (?:must|should|may) never (?:be {_ON}|run|start) (?:while|when|if) {_SIG} is {_ON}$", re.I
        ),
        lambda m: f"{m[2]} -> NOT {m[1]}",
    ),
    (
        re.compile(
            rf"^{_SIG} (?:must|should|may) only (?:be {_ON}|run|start) (?:if|while|when) {_SIG} is ({_ON}|{_OFF})$",
            re.I,
        ),
        lambda m: f"{m[1]} -> {m[2]}" if re.fullmatch(_ON, m[3], re.I) else f"{m[1]} -> NOT {m[2]}",
    ),
    (
        re.compile(
            rf"^{_SIG} (?:must|should|may) (?:only )?(?:start|run|be {_ON}) (?:only )?after {_SIG}"
            rf"(?: is| was| has been)?(?: {_ON})?(?: since (?:the )?(?:last )?{_SIG})?$",
            re.I,
        ),
        lambda m: f"{m[1]} -> SINCE({m[2]}, {m[3]})" if m[3] else f"{m[1]} -> EVER({m[2]})",
    ),
    (
        re.compile(rf"^{_SIG} (?:must|should) never be {_ON}$", re.I),
        lambda m: f"NOT {m[1]}",
    ),
    (
        re.compile(rf"^{_SIG} (?:must|should) always be {_ON}$", re.I),
        lambda m: f"{m[1]}",
    ),
]


_DUR = r"(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|secs?|seconds?|min|mins|minutes?)"
_BE = r"(?:is|are|must be|should be|shall be|turns|turn|goes|go|must turn|must go|becomes|must become)"


def _ms(num: str, unit: str) -> int:
    u = unit.lower()
    mult = 1 if u.startswith("m") and not u.startswith("min") else 60_000 if u.startswith("min") else 1000
    return round(float(num) * mult)


def _state(sig: str, word: str | None) -> str:
    """'X' or 'NOT X' depending on an on/off word (missing word = on)."""
    if word and re.fullmatch(_OFF, word, re.I):
        return f"NOT {sig}"
    return sig


_X = rf"{_SIG}(?: is| are)?(?: ({_ON}|{_OFF}))?"
_TIMED: list[tuple[re.Pattern, Callable[[re.Match], str]]] = [
    (  # after START_PB, MOTOR is on within 100 ms [unless E_STOP]
        re.compile(
            rf"^(?:after|when|whenever|once|if) {_X},? (?:then )?{_SIG} {_BE} ({_ON}|{_OFF}) within {_DUR}"
            r"(?: unless (.+))?$",
            re.I,
        ),
        lambda m: _responds(_state(m[1], m[2]), _state(m[3], m[4]), _ms(m[5], m[6]), _condition(m[7])),
    ),
    (  # if LEVEL_HIGH for 2 s then ALARM [within 500 ms]
        re.compile(
            rf"^(?:if|when|whenever) {_X} for (?:at least |more than |longer than )?{_DUR},? (?:then )?"
            rf"{_SIG}(?: {_BE} ({_ON}|{_OFF}))?(?: within {_DUR})?$",
            re.I,
        ),
        lambda m: (
            _responds(f"HELD({_state(m[1], m[2])}, {_ms(m[3], m[4])})", _state(m[5], m[6]), _ms(m[7], m[8]), None)
            if m[7]
            else f"HELD({_state(m[1], m[2])}, {_ms(m[3], m[4])}) -> {_state(m[5], m[6])}"
        ),
    ),
    (  # PUMP must never be on for more than 30 s / must not run longer than 30 s
        re.compile(
            rf"^{_SIG} (?:must|should|may) (?:never|not) (?:be ({_ON}|{_OFF})|run|stay ({_ON}|{_OFF})) "
            rf"(?:for )?(?:more|longer) than {_DUR}$",
            re.I,
        ),
        lambda m: f"NOT HELD({_state(m[1], m[2] or m[3])}, {_ms(m[4], m[5]) + 1})",
    ),
]


def _condition(text: str | None) -> str | None:
    """'E_STOP or STOP_PB is pressed' -> 'E_STOP OR STOP_PB' (signals joined by and/or/not)."""
    if not text:
        return None
    words = re.sub(
        rf"\b(?:is|are) ({_ON}|{_OFF})\b", lambda m: "" if re.fullmatch(_ON, m[1], re.I) else "= FALSE", text
    )
    out = []
    for w in words.split():
        u = w.upper()
        if u in ("OR", "AND", "NOT", "=", "FALSE", "TRUE") or re.fullmatch(r"[A-Z_][A-Z0-9_.]*", u):
            out.append(u)
        else:
            raise PropertyError(f"cannot read the 'unless' condition '{text}'")
    return " ".join(out)


def _responds(trigger: str, response: str, ms: int, unless: str | None) -> str:
    if unless:
        return f"RESPONDS(({trigger}) AND NOT ({unless}), {response}, {ms}, {unless})"
    return f"RESPONDS({trigger}, {response}, {ms})"


def property_from_english(sentence: str) -> Property:
    """Translate one plain-English safety requirement into a property (offline, rule-based).

    Raises PropertyError with a helpful message for sentences it does not understand;
    callers can then fall back to an LLM or ask for the formal syntax."""
    s = sentence.strip().rstrip(".!")
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\b[Tt]he\s+", "", s)
    # "the motor MOTOR", "output PUMP": drop a descriptive word in front of an ALL-CAPS signal name
    s = re.sub(rf"\b(?:{_NOUNS})\s+(?=[A-Z][A-Z0-9_]+\b)", "", s)
    for pattern, build in [*_TIMED, *_PATTERNS]:
        m = pattern.match(s)
        if m:
            text = build(m).upper()
            return parse_property(text, sentence.strip(), "spec", f"from: “{sentence.strip()}”")
    raise PropertyError(
        f"could not understand “{sentence.strip()}”. Try a pattern like 'A and B must never be on together', "
        "'when E_STOP is pressed MOTOR must be off', 'MOTOR may only run after START_PB since E_STOP', "
        "'after START_PB, MOTOR is on within 100 ms unless E_STOP', 'if LEVEL_HIGH for 2 s then ALARM', "
        "or write the property directly, e.g. 'E_STOP -> NOT MOTOR'."
    )
