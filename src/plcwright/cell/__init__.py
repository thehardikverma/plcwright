"""Pick-and-place work cell model shared by the built-in simulator and the ROS 2 / Gazebo integration.

The cell is an infeed conveyor with an end stop, a photo-eye and a colour sensor at the pick position,
a 4-axis articulated arm with a gripper, and two bins. The geometry, kinematics and the robot
controller's PLC handshake live here so the Python simulator and the 3D digital twin behave the same.
"""

from .arm import (
    ARM,
    HOME,
    ArmDriver,
    ArmGeometry,
    KinematicArmDriver,
    PoseLibrary,
    fk,
    ik,
)
from .robot import RobotController, RobotState

__all__ = [
    "ARM",
    "HOME",
    "ArmDriver",
    "ArmGeometry",
    "KinematicArmDriver",
    "PoseLibrary",
    "RobotController",
    "RobotState",
    "fk",
    "ik",
]
