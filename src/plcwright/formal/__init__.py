"""Formal verification: prove safety properties of a PLC program for *all* inputs.

>>> from plcwright.formal import prove
>>> report = prove(open("motor.st").read(), station="conveyor")   # doctest: +SKIP
>>> report.ok
True
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..st import parse
from ..stations import station_for_program
from .checker import CheckerError, CheckResult, PropertyResult, ReachResult, Step, check, parse_value
from .props import (
    Property,
    PropertyError,
    parse_property,
    property_from_english,
    station_assumptions,
    station_properties,
)


def prove(
    code: str,
    *,
    station: str | None = "auto",
    properties: Sequence[str] = (),
    specs: Sequence[str] = (),
    reach: Sequence[str] = (),
    assume: Sequence[str] = (),
    use_station_properties: bool = True,
    domains: dict | None = None,
    fixed: dict | None = None,
    initial: dict | None = None,
    mode: str | None = None,
    scan_ms: int = 10,
    max_states: int = 200_000,
    max_depth: int | None = None,
    time_limit_s: float = 60.0,
) -> CheckResult:
    """Parse `code` and model-check station-derived plus user properties.

    `properties` are formal (``E_STOP -> NOT MOTOR``); `specs` are plain-English
    sentences translated offline (``when E_STOP is pressed, MOTOR must be off``).
    """
    program = parse(code)
    props: list[Property] = []
    assumptions: list[Property] = []
    st: Any = None
    if station not in (None, "none"):
        st = station_for_program(program, station)
        binding = st.bind(program)
        if use_station_properties:
            props += station_properties(program, st, binding)
        assumptions += station_assumptions(st, binding)
    props += [parse_property(t) for t in properties]
    props += [property_from_english(s) for s in specs]
    assumptions += [parse_property(t, origin="user") for t in assume]
    if not props and not reach:
        raise CheckerError("nothing to prove: give a property (--prop/--spec) or a station with safety metadata")
    goals = [parse_property(t, origin="user") for t in reach]
    # reachability of the main actuators guards against vacuous proofs ("MOTOR never runs, so it is always safe")
    if st is not None:
        binding = st.bind(program)
        for sig in st.run_outputs:
            v = binding.mapped.get(sig)
            if v and v not in {g.text for g in goals}:
                goals.append(parse_property(v, f"{sig} can turn ON", "station"))
    result = check(
        program,
        props,
        assumptions=assumptions,
        reach=goals,
        domains=domains,
        fixed=fixed,
        initial=initial,
        mode=mode,
        scan_ms=scan_ms,
        max_states=max_states,
        max_depth=max_depth,
        time_limit_s=time_limit_s,
    )
    if st is not None:
        result.notes.insert(0, f"station: {st.id} ({st.title})")
    return result


__all__ = [
    "CheckResult",
    "CheckerError",
    "Property",
    "PropertyError",
    "PropertyResult",
    "ReachResult",
    "Step",
    "check",
    "parse_property",
    "parse_value",
    "property_from_english",
    "prove",
    "station_assumptions",
    "station_properties",
]
