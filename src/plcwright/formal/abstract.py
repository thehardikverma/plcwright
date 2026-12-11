"""Time-free abstractions of the IEC timers for exhaustive state exploration.

A concrete TON remembers *when* it started, so the state space of a program
with timers is infinite. For safety proofs we do not need the exact time: we
replace each timer by a small automaton whose "time has elapsed" moment is a
nondeterministic choice made by an :class:`Oracle`. Every behaviour of the
real timer (for any preset and any scan time) is one of the behaviours of the
abstract timer, so a property proved on the abstraction holds for the real
program. The converse is not true: a counterexample may depend on timers
racing in an order the real presets would not allow, which is why the checker
replays every counterexample concretely before calling it confirmed.
"""

from __future__ import annotations

from typing import Any

from ..st.stdlib import FunctionBlock


class Oracle:
    """Supplies (and enumerates) the nondeterministic choices made during one scan.

    The checker calls :meth:`start` with a prefix of choices, runs one scan,
    then asks :meth:`advance` for the next untried prefix. Choices are
    explored depth-first, ``False`` (timer still running) before ``True``
    (timer elapsed), so every combination of choice outcomes is visited once.
    """

    def __init__(self) -> None:
        self.prefix: list[bool] = []
        self.made: list[tuple[str, bool]] = []

    def start(self, prefix: list[bool]) -> None:
        self.prefix = list(prefix)
        self.made = []

    def choose(self, label: str) -> bool:
        # the same timer asked twice in one scan (or the same-named timer of a second program in
        # an equivalence check) gets the same answer: it is the same moment in time
        for made_label, made_value in self.made:
            if made_label == label:
                return made_value
        i = len(self.made)
        value = self.prefix[i] if i < len(self.prefix) else False
        self.made.append((label, value))
        return value

    def advance(self) -> list[bool] | None:
        """Next choice prefix to try after the scan that just ran, or None when exhausted."""
        values = [v for _, v in self.made]
        while values and values[-1]:
            values.pop()
        if not values:
            return None
        values[-1] = True
        return values

    def events(self) -> list[str]:
        """Human-readable list of the 'timer elapsed' choices made in the last scan."""
        return [label for label, v in self.made if v]


class _AbstractTimer(FunctionBlock):
    INPUTS = {"IN": False, "PT": 0}
    OUTPUTS = {"Q": False, "ET": 0}
    KIND = "TIMER"

    def __init__(self, name: str, oracle: Oracle) -> None:
        super().__init__()
        self.name = name
        self.oracle = oracle
        self.prev_in = False

    # state used for hashing/restoring; the oracle and the name are not state
    def state_items(self) -> tuple:
        return tuple((k, v) for k, v in sorted(self.__dict__.items()) if k not in ("oracle", "name", "calls"))

    def restore(self, items: tuple) -> None:
        for k, v in items:
            setattr(self, k, v)

    def elapsed(self) -> bool:
        if self.PT <= 0:  # a zero preset elapses immediately (deterministic)
            return True
        return self.oracle.choose(f"{self.name} ({self.KIND}) time elapsed")

    def execute(self, now_ms: int) -> None:  # pragma: no cover - abstract
        raise NotImplementedError


class AbstractTON(_AbstractTimer):
    """On-delay: Q may become TRUE at any scan after IN has been TRUE for at least one earlier scan."""

    KIND = "TON"

    def execute(self, now_ms: int) -> None:
        if not self.IN:
            self.Q, self.ET = False, 0
        elif not self.Q and (self.prev_in or self.PT <= 0) and self.elapsed():
            self.Q, self.ET = True, self.PT
        self.prev_in = bool(self.IN)


class AbstractTOF(_AbstractTimer):
    """Off-delay: Q follows IN up; after IN falls, Q may drop at any later scan."""

    KIND = "TOF"

    def execute(self, now_ms: int) -> None:
        if self.IN:
            self.Q, self.ET = True, 0
        elif self.Q and (not self.prev_in or self.PT <= 0) and self.elapsed():
            self.Q, self.ET = False, self.PT
        self.prev_in = bool(self.IN)


class AbstractTP(_AbstractTimer):
    """Pulse: a rising edge of IN starts a pulse; the pulse may end at any later scan."""

    KIND = "TP"

    def __init__(self, name: str, oracle: Oracle) -> None:
        super().__init__(name, oracle)
        self.running = False
        self.done = False

    def execute(self, now_ms: int) -> None:
        if not self.running and not self.done and self.IN and not self.prev_in:
            self.running = self.PT > 0
            self.done = self.PT <= 0
            self.Q = self.running
        elif self.running and self.elapsed():
            self.running, self.done, self.Q, self.ET = False, True, False, self.PT
        if self.done and not self.IN:
            self.done, self.ET = False, 0
        self.prev_in = bool(self.IN)


ABSTRACT_TIMERS: dict[str, type[_AbstractTimer]] = {"TON": AbstractTON, "TOF": AbstractTOF, "TP": AbstractTP}


def is_abstract(fb: Any) -> bool:
    return isinstance(fb, _AbstractTimer)
