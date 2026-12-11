"""Built-in simulated stations."""

from __future__ import annotations

from ..st import ast as A
from .base import Binding, Plant, Signal, Station
from .conveyor import ConveyorStation
from .pick_place import PickPlaceStation
from .star_delta import StarDeltaStation
from .tank import TankStation
from .traffic import TrafficStation

STATIONS: dict[str, Station] = {
    s.id: s for s in (ConveyorStation(), TankStation(), TrafficStation(), StarDeltaStation(), PickPlaceStation())
}


def get_station(station_id: str) -> Station:
    try:
        return STATIONS[station_id]
    except KeyError:
        raise ValueError(f"unknown station '{station_id}'. Choose one of: {', '.join(STATIONS)}") from None


def station_for_task(task: str) -> Station:
    scored = sorted(STATIONS.values(), key=lambda s: s.task_score(task), reverse=True)
    return scored[0] if scored[0].task_score(task) > 0 else STATIONS["conveyor"]


def station_for_program(program: A.Program, hint: str | None = None) -> Station:
    if hint and hint != "auto":
        return get_station(hint)
    return max(STATIONS.values(), key=lambda s: s.match_score(program))


__all__ = [
    "STATIONS",
    "Binding",
    "Plant",
    "Signal",
    "Station",
    "get_station",
    "station_for_program",
    "station_for_task",
]
