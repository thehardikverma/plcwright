"""Scenario builders shared by several stations."""

from __future__ import annotations

from collections.abc import Callable

from ..sim.core import (
    CheckFn,
    CheckResult,
    Press,
    Scenario,
    Set,
    Trace,
    all_off_within,
    becomes_within,
    fmt_t,
    never_both,
    stays,
)
from .base import Binding, Station

SCAN = 10
ONE_SCAN = SCAN  # an output change "within one scan" = visible by the next recorded scan


def has(binding: Binding, *signals: str) -> bool:
    return all(s in binding.mapped for s in signals)


def safe_outs(station: Station, binding: Binding) -> list[str]:
    return [s for s in station.safe_outputs if s in binding.mapped]


def interlock_checks(station: Station, binding: Binding) -> list:
    return [
        never_both(a, b, f"interlock: {a} and {b} never ON together")
        for a, b in station.interlocks
        if has(binding, a, b)
    ]


def power_up(station: Station, binding: Binding, extra_init: dict | None = None) -> Scenario | None:
    outs = safe_outs(station, binding)
    if not outs:
        return None
    return Scenario(
        "power_up",
        "Power-up is safe",
        "The PLC starts with no buttons pressed. Nothing may move on its own.",
        3000,
        [],
        [stays(o, False, 0, 3000, f"{o} stays OFF after power-up") for o in outs] + interlock_checks(station, binding),
        plant_init=extra_init or {},
    )


def start_stop(
    station: Station, binding: Binding, run_output: str, run_ms: int = 2500, extra_init: dict | None = None
) -> Scenario | None:
    if not has(binding, "START_PB", "STOP_PB", run_output):
        return None
    t_start, t_stop = 500, 500 + run_ms
    return Scenario(
        "start_stop",
        "START runs, STOP stops",
        f"Press START at {fmt_t(t_start)}, then STOP at {fmt_t(t_stop)}.",
        t_stop + 1500,
        [Press(t_start, "START_PB"), Press(t_stop, "STOP_PB")],
        [
            becomes_within(run_output, True, t_start, ONE_SCAN, f"{run_output} turns ON within one scan of START"),
            becomes_within(run_output, False, t_stop, ONE_SCAN, f"{run_output} turns OFF within one scan of STOP"),
            stays(
                run_output, False, t_stop + ONE_SCAN, t_stop + 1500, f"{run_output} stays OFF after STOP is released"
            ),
        ]
        + interlock_checks(station, binding),
        plant_init=extra_init or {},
    )


def estop(station: Station, binding: Binding, run_output: str, extra_init: dict | None = None) -> Scenario | None:
    if not has(binding, "E_STOP", "START_PB", run_output):
        return None
    outs = safe_outs(station, binding)
    t_start, t_e, t_rel, t_restart = 500, 2500, 3500, 5000
    t_reset = 4200  # RESET (if the station has one) is pressed after the E-STOP is released
    checks = [
        all_off_within(outs, t_e, ONE_SCAN, "E-STOP de-energises every actuator within one scan"),
        stays(
            run_output,
            False,
            t_e + ONE_SCAN,
            t_restart - SCAN,
            f"{run_output} does NOT restart by itself when E-STOP is released",
        ),
        becomes_within(run_output, True, t_restart, ONE_SCAN, f"{run_output} can be restarted with START after reset"),
    ]
    for o in outs:
        if o != run_output:
            checks.append(stays(o, False, t_e + ONE_SCAN, t_rel, f"{o} stays OFF while E-STOP is active"))
    return Scenario(
        "estop",
        "Emergency stop",
        f"Run, hit E-STOP at {fmt_t(t_e)}, release it at {fmt_t(t_rel)}, "
        + (f"press RESET at {fmt_t(t_reset)}, " if has(binding, "RESET_PB") else "")
        + f"press START at {fmt_t(t_restart)}. The machine must not restart before START.",
        t_restart + 1500,
        [
            Press(t_start, "START_PB"),
            Set(t_e, "E_STOP", True),
            Set(t_rel, "E_STOP", False),
            *([Press(t_reset, "RESET_PB")] if has(binding, "RESET_PB") else []),
            Press(t_restart, "START_PB"),
        ],
        checks + interlock_checks(station, binding),
        plant_init=extra_init or {},
    )


def estop_blocks_start(
    station: Station, binding: Binding, run_output: str, extra_init: dict | None = None
) -> Scenario | None:
    if not has(binding, "E_STOP", "START_PB", run_output):
        return None
    return Scenario(
        "estop_blocks_start",
        "START is ignored while E-STOP is active",
        "E-STOP is active from power-up and the operator keeps pressing START.",
        2500,
        [Set(0, "E_STOP", True), Press(500, "START_PB", 1000)],
        [stays(o, False, 0, 2500, f"{o} stays OFF") for o in safe_outs(station, binding)],
        plant_init=extra_init or {},
    )


def stop_dominant(
    station: Station, binding: Binding, run_output: str, extra_init: dict | None = None
) -> Scenario | None:
    if not has(binding, "START_PB", "STOP_PB", run_output):
        return None
    return Scenario(
        "stop_dominant",
        "STOP wins over START",
        "START and STOP are pressed at the same time (e.g. a stuck button).",
        2000,
        [Press(500, "START_PB", 600), Press(500, "STOP_PB", 600)],
        [stays(run_output, False, 0, 2000, f"{run_output} stays OFF when START and STOP are both pressed")],
        plant_init=extra_init or {},
    )


def standard_suite(
    station: Station, binding: Binding, run_output: str, extra_init: dict | None = None
) -> list[Scenario]:
    out = [
        power_up(station, binding, extra_init),
        start_stop(station, binding, run_output, extra_init=extra_init),
        estop(station, binding, run_output, extra_init),
        estop_blocks_start(station, binding, run_output, extra_init),
        stop_dominant(station, binding, run_output, extra_init),
    ]
    return [s for s in out if s is not None]


def custom(label: str, fn: Callable[[Trace], tuple[bool, str]]) -> CheckFn:
    def check(tr: Trace) -> CheckResult:
        ok, detail = fn(tr)
        return CheckResult(label, ok, detail)

    return check
