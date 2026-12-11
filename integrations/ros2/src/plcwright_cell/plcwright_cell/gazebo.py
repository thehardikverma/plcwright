"""Show the plant's parts in Gazebo: spawn them as small static boxes and move them with set_pose.

The plant (plcwright.stations.pick_place) is the authority for where a part is; Gazebo is the 3D
view. The services are bridged by ros_gz_bridge (see cell.launch.py)."""

from __future__ import annotations

from geometry_msgs.msg import Pose
from rclpy.node import Node
from ros_gz_interfaces.msg import Entity, EntityFactory
from ros_gz_interfaces.srv import SetEntityPose, SpawnEntity

PART_SDF = """<?xml version="1.0"?>
<sdf version="1.9"><model name="{name}"><static>true</static><link name="link">
<visual name="v"><geometry><box><size>{s} {s} {s}</size></box></geometry>
<material><ambient>{c} 1</ambient><diffuse>{c} 1</diffuse></material></visual>
</link></model></sdf>"""
RED = "0.85 0.1 0.1"
GREY = "0.62 0.64 0.67"


class GazeboParts:
    def __init__(self, node: Node, world: str = "cell", size: float = 0.06):
        self.node = node
        self.size = size
        self._spawn = node.create_client(SpawnEntity, f"/world/{world}/create")
        self._pose = node.create_client(SetEntityPose, f"/world/{world}/set_pose")
        self._spawned: set[int] = set()
        self._last: dict[int, tuple[float, float, float]] = {}
        self._pending = 0
        self.spawned = 0
        self.moves = 0

    def ready(self) -> bool:
        return self._spawn.service_is_ready() and self._pose.service_is_ready()

    def sync(self, poses: dict[int, tuple[float, float, float]], red: dict[int, bool]) -> None:
        if not self.ready():
            return
        for pid, xyz in poses.items():
            if pid not in self._spawned:
                self._spawned.add(pid)
                self._spawn_part(pid, xyz, red.get(pid, False))
                self._last[pid] = xyz
                continue
            prev = self._last.get(pid)
            if prev is not None and max(abs(a - b) for a, b in zip(prev, xyz)) < 0.002:
                continue
            if self._pending > 20:  # Gazebo is slow to answer: skip this frame rather than queue up
                return
            self._last[pid] = xyz
            req = SetEntityPose.Request()
            req.entity = Entity(name=f"part_{pid}", type=Entity.MODEL)
            req.pose = _pose(xyz)
            self._pending += 1
            self.moves += 1
            self._pose.call_async(req).add_done_callback(self._done)

    def _spawn_part(self, pid: int, xyz: tuple[float, float, float], red: bool) -> None:
        req = SpawnEntity.Request()
        req.entity_factory = EntityFactory(
            name=f"part_{pid}",
            sdf=PART_SDF.format(name=f"part_{pid}", s=self.size, c=RED if red else GREY),
            pose=_pose(xyz),
            allow_renaming=False,
        )
        self.spawned += 1
        self._pending += 1
        self._spawn.call_async(req).add_done_callback(self._done)

    def _done(self, _fut) -> None:
        self._pending -= 1


def _pose(xyz: tuple[float, float, float]) -> Pose:
    p = Pose()
    p.position.x, p.position.y, p.position.z = (float(v) for v in xyz)
    p.orientation.w = 1.0
    return p
