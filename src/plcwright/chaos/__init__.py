"""Chaos testing: inject field faults (stuck sensors, broken wires, contact bounce, delays,
scan-time jitter, power blips) into the simulation and check that the program stays safe.

>>> from plcwright.chaos import chaos
>>> report = chaos(open("sorting.st").read())    # doctest: +SKIP
>>> report.score, [f.message for f in report.findings]   # doctest: +SKIP
"""

from __future__ import annotations

from collections.abc import Sequence

from ..st import parse
from ..stations import station_for_program
from .faults import KINDS, Fault, FaultSpecError, default_faults, parse_fault
from .runner import ChaosReport, FaultSummary, Finding, RunResult, Violation, run_campaign, run_with_faults


def chaos(
    code: str,
    *,
    station: str | None = "auto",
    faults: Sequence[str] | None = None,
    scenarios: Sequence[str] | None = None,
    fuzz: int = 0,
    seed: int = 0,
    task: str = "",
    max_seconds: float = 120.0,
) -> ChaosReport:
    """Parse `code` and run a chaos campaign on its station (default fault catalogue unless `faults` given)."""
    program = parse(code)
    st = station_for_program(program, station)
    parsed = [parse_fault(f) for f in faults] if faults else None
    if parsed:
        mapped = st.bind(program).mapped
        for f in parsed:
            if f.signal and f.signal not in mapped:
                raise FaultSpecError(
                    f"fault '{f.label}': {f.signal} is not a {st.id} signal used by this program "
                    f"(available: {', '.join(s.name for s in st.inputs if s.name in mapped)})"
                )
    return run_campaign(program, st, parsed, scenarios, fuzz, seed, task, max_seconds)


__all__ = [
    "KINDS",
    "ChaosReport",
    "Fault",
    "FaultSpecError",
    "FaultSummary",
    "Finding",
    "RunResult",
    "Violation",
    "chaos",
    "default_faults",
    "parse_fault",
    "run_campaign",
    "run_with_faults",
]
