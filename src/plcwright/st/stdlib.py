"""IEC 61131-3 standard function blocks and functions used by the simulator.

Timers work on the interpreter's simulated clock (milliseconds), so a 2 s
TON really takes 2 s of *simulated* time, independent of the PC's speed."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any


class FunctionBlock:
    INPUTS: dict = {}
    OUTPUTS: dict = {}

    def __init__(self):
        for k, v in {**self.INPUTS, **self.OUTPUTS}.items():
            setattr(self, k, v)
        self.calls = 0

    def __getattr__(self, name: str) -> Any:  # declared dynamically from INPUTS/OUTPUTS
        raise AttributeError(name)

    def members(self):
        return set(self.INPUTS) | set(self.OUTPUTS)

    def execute(self, now_ms: int):  # pragma: no cover - abstract
        raise NotImplementedError

    def snapshot(self):
        return {k: getattr(self, k) for k in list(self.INPUTS) + list(self.OUTPUTS)}


class TON(FunctionBlock):
    """On-delay: Q goes TRUE after IN has been TRUE for PT."""

    INPUTS = {"IN": False, "PT": 0}
    OUTPUTS = {"Q": False, "ET": 0}

    def __init__(self):
        super().__init__()
        self._start = None

    def execute(self, now_ms):
        if not self.IN:
            self._start = None
            self.Q, self.ET = False, 0
            return
        if self._start is None:
            self._start = now_ms
        self.ET = min(now_ms - self._start, self.PT)
        self.Q = self.ET >= self.PT


class TOF(FunctionBlock):
    """Off-delay: Q follows IN rising, stays TRUE for PT after IN falls."""

    INPUTS = {"IN": False, "PT": 0}
    OUTPUTS = {"Q": False, "ET": 0}

    def __init__(self):
        super().__init__()
        self._start = None

    def execute(self, now_ms):
        if self.IN:
            self._start = None
            self.Q, self.ET = True, 0
            return
        if not self.Q:
            self.ET = 0 if self._start is None else self.PT
            return
        if self._start is None:
            self._start = now_ms
        self.ET = min(now_ms - self._start, self.PT)
        if self.ET >= self.PT:
            self.Q = False


class TP(FunctionBlock):
    """Pulse: Q is TRUE for exactly PT after a rising edge of IN."""

    INPUTS = {"IN": False, "PT": 0}
    OUTPUTS = {"Q": False, "ET": 0}

    def __init__(self):
        super().__init__()
        self._start = None
        self._prev = False

    def execute(self, now_ms):
        if self._start is None and self.IN and not self._prev:
            self._start = now_ms
        if self._start is not None:
            self.ET = min(now_ms - self._start, self.PT)
            if self.ET >= self.PT:
                self.Q = False
                if not self.IN:
                    self._start = None
                    self.ET = 0
            else:
                self.Q = True
        else:
            self.Q, self.ET = False, 0
        self._prev = bool(self.IN)


class R_TRIG(FunctionBlock):
    INPUTS = {"CLK": False}
    OUTPUTS = {"Q": False}

    def __init__(self):
        super().__init__()
        self._m = False

    def execute(self, now_ms):
        self.Q = bool(self.CLK) and not self._m
        self._m = bool(self.CLK)


class F_TRIG(FunctionBlock):
    INPUTS = {"CLK": False}
    OUTPUTS = {"Q": False}

    def __init__(self):
        super().__init__()
        self._m = False

    def execute(self, now_ms):
        self.Q = (not self.CLK) and self._m
        self._m = bool(self.CLK)


class CTU(FunctionBlock):
    INPUTS = {"CU": False, "R": False, "PV": 0}
    OUTPUTS = {"Q": False, "CV": 0}

    def __init__(self):
        super().__init__()
        self._prev = False

    def execute(self, now_ms):
        if self.R:
            self.CV = 0
        elif self.CU and not self._prev:
            self.CV += 1
        self._prev = bool(self.CU)
        self.Q = self.CV >= self.PV


class CTD(FunctionBlock):
    INPUTS = {"CD": False, "LD": False, "PV": 0}
    OUTPUTS = {"Q": False, "CV": 0}

    def __init__(self):
        super().__init__()
        self._prev = False

    def execute(self, now_ms):
        if self.LD:
            self.CV = self.PV
        elif self.CD and not self._prev:
            self.CV -= 1
        self._prev = bool(self.CD)
        self.Q = self.CV <= 0


class CTUD(FunctionBlock):
    INPUTS = {"CU": False, "CD": False, "R": False, "LD": False, "PV": 0}
    OUTPUTS = {"QU": False, "QD": False, "CV": 0}

    def __init__(self):
        super().__init__()
        self._pu = self._pd = False

    def execute(self, now_ms):
        if self.R:
            self.CV = 0
        elif self.LD:
            self.CV = self.PV
        else:
            if self.CU and not self._pu:
                self.CV += 1
            if self.CD and not self._pd:
                self.CV -= 1
        self._pu, self._pd = bool(self.CU), bool(self.CD)
        self.QU = self.CV >= self.PV
        self.QD = self.CV <= 0


class SR(FunctionBlock):
    """Set-dominant bistable."""

    INPUTS = {"S1": False, "R": False}
    OUTPUTS = {"Q1": False}
    Q1: bool

    def execute(self, now_ms):
        self.Q1 = bool(self.S1) or (not self.R and self.Q1)


class RS(FunctionBlock):
    """Reset-dominant bistable (preferred for motor latches)."""

    INPUTS = {"S": False, "R1": False}
    OUTPUTS = {"Q1": False}
    Q1: bool

    def execute(self, now_ms):
        self.Q1 = (not self.R1) and (bool(self.S) or self.Q1)


FB_CLASSES = {c.__name__: c for c in (TON, TOF, TP, R_TRIG, F_TRIG, CTU, CTD, CTUD, SR, RS)}
TIMER_TYPES = {"TON", "TOF", "TP"}


# ------------------------------------------------------------------ functions
def _limit(mn, x, mx):
    return max(mn, min(x, mx))


def _sel(g, a, b):
    return b if g else a


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "ABS": abs,
    "MIN": lambda *a: min(a),
    "MAX": lambda *a: max(a),
    "LIMIT": _limit,
    "SEL": _sel,
    "MOVE": lambda x: x,
    "SQRT": math.sqrt,
    "TRUNC": lambda x: int(x),
    "MUX": lambda k, *a: a[int(k)],
}


def convert(func: str, value):
    """Handle X_TO_Y conversions, e.g. INT_TO_REAL, BOOL_TO_INT, TIME_TO_DINT."""
    _, _, target = func.partition("_TO_")
    target = target.upper()
    if target == "BOOL":
        return bool(value)
    if target in ("REAL", "LREAL"):
        return float(value)
    if target == "TIME":
        return int(value)
    if target == "STRING":
        return str(value)
    return round(value) if isinstance(value, float) else int(value)


def is_conversion(func: str) -> bool:
    return "_TO_" in func
