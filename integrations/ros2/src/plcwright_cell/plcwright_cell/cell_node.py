"""The pick-and-place digital twin node.

It is a Modbus TCP I/O device (PLCwright's VirtualDevice) whose plant is the pick-and-place cell,
ticked on the ROS clock (Gazebo sim time when ``use_sim_time`` is set), with the robot arm moved by
the selected motion backend:

* ``kinematic``    - the ideal arm from plcwright.cell, joint states published by this node (no ros2_control)
* ``ros2_control`` - a JointTrajectoryController on mock hardware or in Gazebo
* ``moveit``       - MoveIt 2 move_group plans every move (collision-aware), executed by the same controller

Any PLC can drive it over Modbus TCP: the plc_node (PLCwright's soft PLC), OpenPLC, or real hardware.

Topics: /cell/io (IOImage), /cell/status (CellStatus), /cell/parts (MarkerArray), /joint_states (kinematic)
Service: /cell/hmi (HmiCommand) - press buttons, set inputs, place parts
"""

from __future__ import annotations

import csv
import json
import os
import time
from pathlib import Path

import rclpy
from plcwright_cell_msgs.msg import CellStatus, IOImage
from plcwright_cell_msgs.srv import HmiCommand
from rclpy.node import Node
from sensor_msgs.msg import JointState
from visualization_msgs.msg import Marker, MarkerArray

from plcwright.bridge import IOMap, VirtualDevice, station_scenario
from plcwright.bridge.cli import _value
from plcwright.cell.arm import LAYOUT, KinematicArmDriver
from plcwright.stations import get_station
from plcwright.stations.pick_place import PickPlacePlant

from . import JOINTS
from .scene import OBSTACLES, part_colours, part_poses

MOTION_BACKENDS = ("kinematic", "ros2_control", "moveit")


class CellNode(Node):
    def __init__(self) -> None:
        super().__init__("plcwright_cell")
        p = self.declare_parameter
        self.scan_ms = int(p("scan_ms", 10).value)
        host = str(p("modbus_host", "127.0.0.1").value)
        port = int(p("modbus_port", 5020).value)
        self.motion = str(p("motion", "kinematic").value)
        scenario = str(p("scenario", "").value)
        self.gazebo_parts = bool(p("gazebo_parts", False).value)
        world = str(p("world", "cell").value)
        self.exit_on_done = bool(p("exit_on_done", False).value)
        self.result_dir = str(p("result_dir", "").value)
        self.startup_timeout = float(p("startup_timeout_s", 180.0).value)
        status_hz = float(p("status_rate_hz", 20.0).value)
        # With a scenario, the machine clock starts only once a PLC is talking to the device, so the
        # scenario's timed events (START at 0.3 s, ...) are never missed by a PLC that starts later.
        self.wait_for_plc = bool(p("wait_for_plc", bool(scenario)).value)
        if self.motion not in MOTION_BACKENDS:
            raise ValueError(f"motion must be one of {MOTION_BACKENDS}, got '{self.motion}'")

        self.station = get_station("pick_place")
        if self.motion == "kinematic":
            self.driver = KinematicArmDriver()
        elif self.motion == "ros2_control":
            from .drivers import TrajectoryArmDriver

            self.driver = TrajectoryArmDriver(self)
        else:
            from .drivers import MoveItArmDriver

            self.driver = MoveItArmDriver(self)
        plant = PickPlacePlant(driver_factory=lambda: self.driver)
        sc = station_scenario(self.station, scenario) if scenario else None
        self.device = VirtualDevice(
            self.station, IOMap.for_station(self.station), sc, host, port, self.scan_ms, plant=plant
        )
        self.plant = plant
        self.device.start(clock=False)  # ticked by our ROS timer below

        self.pub_io = self.create_publisher(IOImage, "/cell/io", 10)
        self.pub_status = self.create_publisher(CellStatus, "/cell/status", 10)
        self.pub_markers = self.create_publisher(MarkerArray, "/cell/parts", 10)
        self.pub_js = self.create_publisher(JointState, "/joint_states", 10) if self.motion == "kinematic" else None
        self.create_service(HmiCommand, "/cell/hmi", self._on_hmi)
        self.gz = None
        if self.gazebo_parts:
            from .gazebo import GazeboParts

            self.gz = GazeboParts(self, world, LAYOUT.part_size)
        self.scene_pub = None
        if self.motion == "moveit":
            from moveit_msgs.msg import PlanningScene

            self.scene_pub = self.create_publisher(PlanningScene, "/planning_scene", 10)
        self._scene_sent = 0
        self.started = False
        self.finished = False
        self._t_wall0 = time.monotonic()
        self._t_start_wall = 0.0
        self._n = 0
        self._status_every = max(1, round(1000 / (status_hz * self.scan_ms)))
        self._last_wait_log = 0.0
        self.create_timer(self.scan_ms / 1000, self._tick)
        self.get_logger().info(
            f"pick-and-place cell on modbus://{host}:{self.device.port} (motion: {self.motion}, "
            f"scan {self.scan_ms} ms{', scenario ' + scenario if scenario else ''})"
        )

    # ------------------------------------------------------------------ cycle
    def _waiting_for(self) -> str | None:
        if self.motion != "kinematic" and not self.driver.ready():  # type: ignore[attr-defined]
            return self.driver.waiting_for()  # type: ignore[attr-defined]
        if self.gz is not None and not self.gz.ready():
            return "the Gazebo create/set_pose services"
        if self.wait_for_plc and not self.device.plc_connected:
            return f"a PLC on modbus port {self.device.port}"
        return None

    def _ready(self) -> bool:
        what = self._waiting_for()
        if what is None:
            return True
        waited = time.monotonic() - self._t_wall0
        if waited - self._last_wait_log > 5:
            self._last_wait_log = waited
            self.get_logger().info(f"waiting for {what} ({waited:.0f} s)")
        if waited > self.startup_timeout:
            self.get_logger().error(f"motion stack not ready after {self.startup_timeout:.0f} s, giving up")
            self._finish(error="motion stack did not come up")
        return False

    def _tick(self) -> None:
        if self.finished:
            return
        if not self.started:
            if not self._ready():
                return
            self.started = True
            self._t_start_wall = time.monotonic()
            self.get_logger().info("motion stack ready, cell running")
        self._send_scene()
        self.device.tick()
        self._n += 1
        if self.pub_js is not None:
            js = JointState(name=list(JOINTS), position=list(self.driver.positions()))
            js.header.stamp = self.get_clock().now().to_msg()
            self.pub_js.publish(js)
        if self._n % self._status_every == 0 or self.device.done.is_set():
            self._publish()
        if self.device.done.is_set():
            self._finish()

    def _publish(self) -> None:
        stamp = self.get_clock().now().to_msg()
        tr = self.device.player.trace
        row = tr.rows[-1] if tr.rows else {}
        st = tr.plant[-1] if tr.plant else self.plant.state()
        t = self.device.player.t_ms / 1000
        self.pub_io.publish(
            IOImage(stamp=stamp, plant_time=t, names=list(row), values=[float(v) for v in row.values()])
        )
        sc = self.device.player.scenario
        done = self.device.done.is_set()
        self.pub_status.publish(
            CellStatus(
                stamp=stamp,
                plant_time=t,
                robot_state=st["robot"],
                robot_step=st["robot_step"],
                motion_backend=self.motion,
                holding=st["held"] is not None,
                parts_on_belt=len(st["parts"]),
                bin_a=st["bin_a"],
                bin_b=st["bin_b"],
                missed_picks=st["missed_picks"],
                zone_violations=st["zone_violations"],
                tip_xyz=[float(v) for v in st["tip"]],
                scenario=sc.name if sc else "",
                scenario_done=done,
                scenario_passed=bool(done and self.device.result().passed),
            )
        )
        poses, red = part_poses(st), part_colours(st)
        self._colours = {**getattr(self, "_colours", {}), **red}
        self.pub_markers.publish(self._markers(poses, stamp))
        if self.gz is not None:
            self.gz.sync(poses, self._colours)

    def _markers(self, poses: dict, stamp) -> MarkerArray:
        arr = MarkerArray()
        for pid, (x, y, z) in poses.items():
            m = Marker()
            m.header.frame_id = "world"
            m.header.stamp = stamp
            m.ns, m.id, m.type, m.action = "parts", pid, Marker.CUBE, Marker.ADD
            m.pose.position.x, m.pose.position.y, m.pose.position.z = x, y, z
            m.pose.orientation.w = 1.0
            m.scale.x = m.scale.y = m.scale.z = LAYOUT.part_size
            red = self._colours.get(pid, False)
            m.color.r, m.color.g, m.color.b, m.color.a = (0.85, 0.1, 0.1, 1.0) if red else (0.62, 0.64, 0.67, 1.0)
            arr.markers.append(m)
        return arr

    def _send_scene(self) -> None:
        if self.scene_pub is None or self._scene_sent >= 5 or self._n % 100:
            return
        from geometry_msgs.msg import Pose
        from moveit_msgs.msg import CollisionObject, PlanningScene
        from shape_msgs.msg import SolidPrimitive

        scene = PlanningScene(is_diff=True)
        for name, (x, y, z), size in OBSTACLES:
            co = CollisionObject(id=name, operation=CollisionObject.ADD)
            co.header.frame_id = "world"
            co.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=list(size))]
            pose = Pose()
            pose.position.x, pose.position.y, pose.position.z = x, y, z
            pose.orientation.w = 1.0
            co.primitive_poses = [pose]
            scene.world.collision_objects.append(co)
        self.scene_pub.publish(scene)
        self._scene_sent += 1

    # ------------------------------------------------------------------ HMI
    def _on_hmi(self, req: HmiCommand.Request, res: HmiCommand.Response) -> HmiCommand.Response:
        player = self.device.player
        try:
            with self.device.image.lock:
                if req.action == "press":
                    player.press(req.name.upper(), int(req.value or 200))
                    res.message = f"pressed {req.name.upper()}"
                elif req.action == "set":
                    player.set(req.name.upper(), _value(req.value or "1"))
                    res.message = f"{req.name.upper()} = {req.value}"
                elif req.action == "event":
                    kv = dict(x.split("=", 1) for x in (req.value or "").split(",") if "=" in x)
                    res.message = player.plant_event(req.name, **{k: _value(v) for k, v in kv.items()})
                else:
                    raise ValueError("action must be press, set or event")
            res.ok = True
        except (ValueError, KeyError, TypeError) as e:
            res.ok, res.message = False, str(e)
        return res

    # ------------------------------------------------------------------ results
    def _finish(self, error: str | None = None) -> None:
        if self.finished:
            return
        self.finished = True
        res = self.device.result()
        if error:
            res.passed, res.error = False, error
        wall = time.monotonic() - (self._t_start_wall or self._t_wall0)
        plant_s = self.device.player.t_ms / 1000
        summary = {
            "motion_backend": self.motion,
            "gazebo_parts": self.gazebo_parts,
            "plant_time_s": plant_s,
            "wall_time_s": round(wall, 2),
            "real_time_factor": round(plant_s / wall, 3) if wall > 0 else None,
            "ticks": self._n,
            **(
                {"moveit_plans": self.driver.plans, "moveit_failures": self.driver.failures}
                if self.motion == "moveit"
                else {}
            ),  # type: ignore[attr-defined]
            **({"gazebo_spawned": self.gz.spawned, "gazebo_pose_updates": self.gz.moves} if self.gz else {}),
        }
        verdict = "PASS" if res.passed else "FAIL"
        self.get_logger().info(f"{verdict} {res.title}: {json.dumps(summary)}")
        for c in res.checks:
            self.get_logger().info(f"  {'ok  ' if c.passed else 'FAIL'} {c.name} - {c.detail}")
        if self.result_dir:
            out = Path(os.path.expanduser(self.result_dir))
            out.mkdir(parents=True, exist_ok=True)
            (out / "result.json").write_text(
                json.dumps({**res.to_dict(include_series=False), "run": summary}, indent=2, default=str)
            )
            self._write_trajectory(out / "trajectory.csv")
            self.get_logger().info(f"wrote {out / 'result.json'} and {out / 'trajectory.csv'}")
        self.device.stop()

    def _write_trajectory(self, path: Path) -> None:
        tr = self.device.player.trace
        sigs = [s.name for s in self.station.inputs + self.station.outputs]
        with path.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                ["t_s", *JOINTS, "tip_x", "tip_y", "tip_z", "robot", "step", "parts_on_belt", "bin_a", "bin_b", *sigs]
            )
            for t, row, st in zip(tr.times, tr.rows, tr.plant):
                w.writerow(
                    [
                        f"{t / 1000:.3f}",
                        *st["joints"],
                        *st["tip"],
                        st["robot"],
                        st["robot_step"],
                        len(st["parts"]),
                        len(st["bin_a"]),
                        len(st["bin_b"]),
                        *[int(row[s]) if isinstance(row.get(s), bool) else row.get(s, "") for s in sigs],
                    ]
                )


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=args)
    node = CellNode()
    try:
        while rclpy.ok() and not node.finished:
            rclpy.spin_once(node, timeout_sec=0.05)
    except KeyboardInterrupt:
        node._finish(error="interrupted")
    finally:
        failed = node.finished and not node.device.result().passed and node.device.player.scenario is not None
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
