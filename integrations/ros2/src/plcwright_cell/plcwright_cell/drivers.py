"""Arm drivers that let PLCwright's robot controller move a ROS 2 arm.

``plcwright.cell.RobotController`` sequences jobs against the small ``ArmDriver`` protocol
(``move_to``, ``halt``, ``at_target``, ``positions``). These implementations put a real motion stack
behind it:

* :class:`TrajectoryArmDriver` - ros2_control ``JointTrajectoryController`` (mock hardware or Gazebo).
* :class:`MoveItArmDriver` - MoveIt 2 ``move_group`` plans a collision-free path to the joint goal and
  executes it through the same controller.

Both read the actual joint positions from ``/joint_states``, so the controller only reports a motion
as finished when the simulated arm has really arrived.
"""

from __future__ import annotations

import threading

from builtin_interfaces.msg import Duration
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

from plcwright.cell.arm import HOME, Joints

from . import JOINTS


def _duration(seconds: float) -> Duration:
    sec = int(seconds)
    return Duration(sec=sec, nanosec=int((seconds - sec) * 1e9))


class TrajectoryArmDriver:
    name = "ros2_control"

    def __init__(self, node: Node, controller: str = "arm_controller", tolerance: float = 0.01):
        self.node = node
        self.tolerance = tolerance
        self._lock = threading.Lock()
        self._q: Joints | None = None
        self._target: Joints = HOME
        self._deadline = 0.0
        self._pub = node.create_publisher(JointTrajectory, f"/{controller}/joint_trajectory", 10)
        node.create_subscription(JointState, "/joint_states", self._on_joint_states, qos_profile_sensor_data)

    def _now(self) -> float:
        return self.node.get_clock().now().nanoseconds / 1e9

    def _on_joint_states(self, msg: JointState) -> None:
        pos = dict(zip(msg.name, msg.position))
        if all(j in pos for j in JOINTS):
            q = tuple(float(pos[j]) for j in JOINTS)
            with self._lock:
                self._q = (q[0], q[1], q[2], q[3])

    # -- readiness ---------------------------------------------------------------------
    def ready(self) -> bool:
        return self._q is not None and self._pub.get_subscription_count() > 0

    def waiting_for(self) -> str:
        if self._q is None:
            return "/joint_states"
        return f"a subscriber on {self._pub.topic_name}"

    # -- ArmDriver -------------------------------------------------------------------
    def positions(self) -> Joints:
        with self._lock:
            return self._q if self._q is not None else HOME

    def move_to(self, target: Joints, duration_s: float) -> None:
        self._target = tuple(float(v) for v in target)  # type: ignore[assignment]
        self._deadline = self._now() + duration_s
        point = JointTrajectoryPoint(
            positions=list(self._target), velocities=[0.0] * len(JOINTS), time_from_start=_duration(duration_s)
        )
        self._pub.publish(JointTrajectory(joint_names=list(JOINTS), points=[point]))

    def halt(self) -> None:
        # An empty trajectory makes the JointTrajectoryController stop and hold the current position.
        self._pub.publish(JointTrajectory(joint_names=list(JOINTS), points=[]))
        self._target = self.positions()
        self._deadline = self._now()

    def update(self, dt_s: float) -> None:
        pass

    def at_target(self) -> bool:
        if self._now() < self._deadline:
            return False
        q = self.positions()
        return max(abs(a - b) for a, b in zip(q, self._target)) <= self.tolerance


class MoveItArmDriver(TrajectoryArmDriver):
    """Joint-space goals planned by MoveIt 2 (OMPL, collision-checked against the cell)."""

    name = "moveit"

    def __init__(self, node: Node, group: str = "arm", controller: str = "arm_controller", tolerance: float = 0.01):
        super().__init__(node, controller, tolerance)
        from moveit_msgs.action import MoveGroup

        self.group = group
        self._MoveGroup = MoveGroup
        self._client = ActionClient(node, MoveGroup, "/move_action")
        self._goal_handle = None
        self._state = "idle"  # idle, planning, executing, succeeded, failed
        self._attempts = 0
        self.plans = 0
        self.failures = 0

    def ready(self) -> bool:
        return super().ready() and self._client.server_is_ready()

    def waiting_for(self) -> str:
        return super().waiting_for() if not super().ready() else "the MoveIt /move_action server"

    def move_to(self, target: Joints, duration_s: float) -> None:
        self._target = tuple(float(v) for v in target)  # type: ignore[assignment]
        self._attempts = 0
        self._send()

    def _send(self) -> None:
        from moveit_msgs.msg import Constraints, JointConstraint, MotionPlanRequest, PlanningOptions

        req = MotionPlanRequest()
        req.group_name = self.group
        req.pipeline_id = "ompl"
        req.num_planning_attempts = 2
        req.allowed_planning_time = 3.0
        req.max_velocity_scaling_factor = 1.0
        req.max_acceleration_scaling_factor = 1.0
        req.start_state.is_diff = True
        req.goal_constraints = [
            Constraints(
                joint_constraints=[
                    JointConstraint(joint_name=j, position=p, tolerance_above=0.002, tolerance_below=0.002, weight=1.0)
                    for j, p in zip(JOINTS, self._target)
                ]
            )
        ]
        goal = self._MoveGroup.Goal(request=req, planning_options=PlanningOptions(plan_only=False))
        self._state = "planning"
        self._attempts += 1
        self.plans += 1
        self._client.send_goal_async(goal).add_done_callback(self._on_goal)

    def _on_goal(self, fut) -> None:
        handle = fut.result()
        if handle is None or not handle.accepted:
            self._fail("goal rejected")
            return
        self._goal_handle = handle
        self._state = "executing"
        handle.get_result_async().add_done_callback(self._on_result)

    def _on_result(self, fut) -> None:
        res = fut.result()
        code = res.result.error_code.val if res is not None else -1
        if code == 1:  # moveit_msgs/MoveItErrorCodes.SUCCESS
            self._state = "succeeded"
        elif self._state != "idle":  # not cancelled by halt()
            self._fail(f"MoveIt error code {code}")

    def _fail(self, why: str) -> None:
        self.failures += 1
        if self._attempts < 3:
            self.node.get_logger().warning(f"MoveIt motion failed ({why}), retrying")
            self._send()
        else:
            self._state = "failed"
            self.node.get_logger().error(f"MoveIt motion failed {self._attempts} times ({why}); robot is stuck")

    def halt(self) -> None:
        self._state = "idle"
        if self._goal_handle is not None:
            self._goal_handle.cancel_goal_async()
            self._goal_handle = None
        super().halt()

    def at_target(self) -> bool:
        if self._state not in ("succeeded", "idle"):
            return False
        q = self.positions()
        return max(abs(a - b) for a, b in zip(q, self._target)) <= self.tolerance
