"""Built-in example programs (used by offline mode, the UI and the tests)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources


@dataclass(frozen=True)
class Example:
    id: str
    title: str
    station: str
    task: str
    keywords: tuple
    unsafe: bool = False

    @property
    def code(self) -> str:
        return resources.files(__package__).joinpath(f"{self.id}.st").read_text(encoding="utf-8")

    def to_dict(self, with_code: bool = False) -> dict:
        d = {"id": self.id, "title": self.title, "station": self.station, "task": self.task, "unsafe": self.unsafe}
        if with_code:
            d["code"] = self.code
        return d


EXAMPLES: list[Example] = [
    Example(
        "conveyor_box_pause",
        "Conveyor with 2 s box pause",
        "conveyor",
        "Start the conveyor when START is pressed, stop on STOP or emergency stop. When the box sensor sees "
        "a box, stop the conveyor for 2 seconds, then restart.",
        ("pause", "wait", "box", "sensor", "seconds", "restart", "conveyor"),
    ),
    Example(
        "conveyor_sorting",
        "Sorting conveyor with diverter",
        "conveyor",
        "Run the conveyor with START/STOP and emergency stop. Tall boxes detected by the height sensor must "
        "be pushed off by the diverter; short boxes continue to the end.",
        ("sort", "divert", "diverter", "tall", "height", "reject", "push"),
    ),
    Example(
        "batch_counter",
        "Batch counter (5 boxes)",
        "conveyor",
        "Run the conveyor until 5 boxes have passed the sensor, then stop and light the batch-done lamp. "
        "RESET clears the count. STOP and emergency stop work at any time.",
        ("count", "counter", "batch", "number", "reset", "done"),
    ),
    Example(
        "motor_start_stop",
        "Motor start/stop latch",
        "conveyor",
        "A motor starts with START and keeps running until STOP or the emergency stop is pressed.",
        ("motor", "latch", "seal", "start", "stop"),
    ),
    Example(
        "tank_level",
        "Tank level control with high-high trip",
        "tank",
        "Keep the tank level between the low and high switches with the fill pump after START. "
        "The high-high switch must stop the pump and raise an alarm until RESET.",
        ("tank", "level", "fill", "pump", "overflow", "hysteresis", "liquid", "water"),
    ),
    Example(
        "traffic_light",
        "Pedestrian crossing",
        "traffic",
        "Pedestrian crossing: cars have green until a pedestrian presses the button, then yellow 3 s, "
        "all red, pedestrian green 7 s, all red, back to car green. FAULT gives flashing yellow.",
        ("traffic", "light", "pedestrian", "crossing", "red", "yellow", "green"),
    ),
    Example(
        "star_delta",
        "Star-delta motor starter",
        "star_delta",
        "Star-delta starter: START closes main and star contactors, after 5 s open star, wait 100 ms, "
        "close delta. STOP, emergency stop or overload drop all contactors.",
        ("star", "delta", "wye", "contactor", "overload", "starter"),
    ),
    Example(
        "pick_place_cell",
        "Pick-and-place robot cell",
        "pick_place",
        "Robot cell: run the infeed conveyor after START. When a part reaches the end stop, command the robot "
        "to pick it and place grey parts in bin A and red parts in bin B using the READY/START/DONE handshake. "
        "Never move the conveyor while the robot is in the conveyor zone. STOP and emergency stop work at any time.",
        ("robot", "arm", "pick", "place", "gripper", "bin", "cell", "handshake"),
    ),
    Example(
        "unsafe_conveyor",
        "Unsafe conveyor (linter demo)",
        "conveyor",
        "Deliberately unsafe program that shows what the safety checker catches.",
        ("unsafe", "demo", "bad"),
        unsafe=True,
    ),
]

BY_ID = {e.id: e for e in EXAMPLES}


def get_example(example_id: str) -> Example:
    try:
        return BY_ID[example_id]
    except KeyError:
        raise ValueError(f"unknown example '{example_id}'. Available: {', '.join(BY_ID)}") from None


def best_match(task: str, station: str | None = None) -> tuple[Example, float]:
    """Pick the built-in example closest to a task description (keyword overlap)."""
    words = set(re.findall(r"[a-z]+", (task or "").lower()))
    best, best_score = EXAMPLES[0], -1.0
    for e in EXAMPLES:
        if e.unsafe and "unsafe" not in words:
            continue
        score: float = sum(2 for k in e.keywords if any(w.startswith(k) for w in words))
        score += 0.2 * len(words & set(re.findall(r"[a-z]+", e.task.lower())))
        if station and e.station == station:
            score += 3
        if score > best_score:
            best, best_score = e, score
    return best, best_score
