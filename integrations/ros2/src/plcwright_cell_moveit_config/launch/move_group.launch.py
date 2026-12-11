"""move_group for the PLCwright cell arm.  Args: hardware:=mock|gazebo  use_sim_time:=false|true"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from moveit_configs_utils import MoveItConfigsBuilder


def moveit_config(hardware: str):
    desc = get_package_share_directory("plcwright_cell_description")
    return (
        MoveItConfigsBuilder("plcwright_cell_arm", package_name="plcwright_cell_moveit_config")
        .robot_description(
            file_path=os.path.join(desc, "urdf", "cell_arm.urdf.xacro"),
            mappings={"hardware": hardware, "controllers": os.path.join(desc, "config", "controllers.yaml")},
        )
        .robot_description_semantic(file_path="config/plcwright_cell_arm.srdf")
        .robot_description_kinematics(file_path="config/kinematics.yaml")
        .joint_limits(file_path="config/joint_limits.yaml")
        .trajectory_execution(file_path="config/moveit_controllers.yaml")
        .planning_pipelines(pipelines=["ompl"], default_planning_pipeline="ompl")
        .planning_scene_monitor(
            publish_robot_description=False,
            publish_robot_description_semantic=True,
            publish_planning_scene=True,
            publish_geometry_updates=True,
            publish_state_updates=True,
            publish_transforms_updates=True,
        )
        .to_moveit_configs()
    )


def _launch(context):
    hardware = LaunchConfiguration("hardware").perform(context)
    sim_time = LaunchConfiguration("use_sim_time").perform(context).lower() == "true"
    cfg = moveit_config(hardware)
    return [
        Node(
            package="moveit_ros_move_group",
            executable="move_group",
            output="screen",
            parameters=[cfg.to_dict(), {"use_sim_time": sim_time, "publish_robot_description_semantic": True}],
        )
    ]


def generate_launch_description():
    return LaunchDescription(
        [
            DeclareLaunchArgument("hardware", default_value="mock"),
            DeclareLaunchArgument("use_sim_time", default_value="false"),
            OpaqueFunction(function=_launch),
        ]
    )
