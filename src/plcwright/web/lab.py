"""Web API for the ideas-lab features: ``/api/prove`` (model checking) and ``/api/chaos`` (fault injection).

The request is validated here and capped (time, depth, list sizes) because the work runs on the server's CPU for
whoever holds the access token; the lab internals in :mod:`plcwright.formal` and :mod:`plcwright.chaos` are only called.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from typing import Any

from ..examples import BY_ID as EXAMPLES_BY_ID

MAX_ITEMS = 20  # properties / goals / faults per request
MAX_ITEM_LEN = 400
PROVE_TIME = (20.0, 60.0)  # default, maximum seconds
PROVE_DEPTH = (200, 500)
PROVE_STATES = 200_000
CHAOS_TIME = (60.0, 120.0)
MAX_FUZZ = 200


@dataclass(frozen=True)
class Sample:
    """A small program with a known flaw that plain tests miss (shown in the Prove and Chaos tabs)."""

    id: str
    title: str
    station: str
    note: str

    @property
    def code(self) -> str:
        return resources.files(__package__).joinpath("samples").joinpath(f"{self.id}.st").read_text(encoding="utf-8")

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "station": self.station, "note": self.note}


SAMPLES: list[Sample] = [
    Sample(
        "sorter_restart_bug",
        "Sorter that restarts by itself",
        "conveyor",
        "Passes the normal checks; prove finds an input sequence that restarts the motor without a START press.",
    ),
    Sample(
        "tank_no_hh",
        "Tank that ignores the high-high switch",
        "tank",
        "Passes the normal checks; chaos shows the tank overflowing when a level switch sticks.",
    ),
]
SAMPLES_BY_ID = {s.id: s for s in SAMPLES}


def program_from_request(data: dict) -> tuple[str, str | None]:
    """The program to analyse: ``{"code": ...}`` or ``{"example": id}`` (built-in example or lab sample).

    Returns ``(code, station)``; the station is the example's own one when an example was named."""
    ex = data.get("example")
    if ex not in (None, ""):
        if not isinstance(ex, str):
            raise ValueError('"example" must be an example id')
        if ex in SAMPLES_BY_ID:
            return SAMPLES_BY_ID[ex].code, SAMPLES_BY_ID[ex].station
        if ex in EXAMPLES_BY_ID:
            return EXAMPLES_BY_ID[ex].code, EXAMPLES_BY_ID[ex].station
        raise ValueError(f"unknown example '{ex}'")
    code = data.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("no program to analyse: add code in the editor or pick an example")
    return code, None


def _lines(data: dict, key: str) -> list[str]:
    raw = data.get(key) or []
    if isinstance(raw, str):
        raw = raw.splitlines()
    if not isinstance(raw, list) or any(not isinstance(x, str) for x in raw):
        raise ValueError(f'"{key}" must be a list of strings')
    items = [x.strip() for x in raw if x.strip()]
    if len(items) > MAX_ITEMS:
        raise ValueError(f'"{key}": at most {MAX_ITEMS} entries')
    if any(len(x) > MAX_ITEM_LEN for x in items):
        raise ValueError(f'"{key}": each entry may be at most {MAX_ITEM_LEN} characters')
    return items


def _num(data: dict, key: str, default: float, maximum: float, kind: type = float) -> Any:
    v = data.get(key)
    if v in (None, ""):
        return default
    if isinstance(v, bool):
        raise ValueError(f'"{key}" must be a number')
    try:
        n = kind(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f'"{key}" must be a number') from None
    if n != n or n < 0:  # NaN or negative
        raise ValueError(f'"{key}" must be zero or more')
    return min(n, maximum)


def _station(data: dict, example_station: str | None) -> str:
    st = data.get("station") or "auto"
    if not isinstance(st, str):
        raise ValueError('"station" must be a station id or "auto"')
    return example_station if example_station and st == "auto" else st


def prove_request(data: dict) -> dict:
    from ..formal import prove

    code, ex_station = program_from_request(data)
    res = prove(
        code,
        station=_station(data, ex_station),
        properties=_lines(data, "properties"),
        specs=_lines(data, "specs"),
        reach=_lines(data, "reach"),
        assume=_lines(data, "assume"),
        max_states=_num(data, "max_states", PROVE_STATES, PROVE_STATES, int),
        max_depth=_num(data, "max_depth", PROVE_DEPTH[0], PROVE_DEPTH[1], int),
        time_limit_s=_num(data, "time_limit", PROVE_TIME[0], PROVE_TIME[1]),
    )
    return res.to_dict()


def chaos_request(data: dict) -> dict:
    from ..chaos import chaos

    code, ex_station = program_from_request(data)
    rep = chaos(
        code,
        station=_station(data, ex_station),
        faults=_lines(data, "faults") or None,
        scenarios=_lines(data, "scenarios") or None,
        fuzz=_num(data, "fuzz", 0, MAX_FUZZ, int),
        seed=_num(data, "seed", 0, 2**31 - 1, int),
        task=str(data.get("task") or "")[:4000],
        max_seconds=_num(data, "time_limit", CHAOS_TIME[0], CHAOS_TIME[1]),
    )
    return rep.to_dict()
