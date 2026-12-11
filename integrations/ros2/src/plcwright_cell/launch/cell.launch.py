"""PLCwright pick-and-place digital twin.

    ros2 launch plcwright_cell cell.launch.py                          # Gazebo (headless) + ros2_control + soft PLC
    ros2 launch plcwright_cell cell.launch.py sim:=gazebo gui:=true    # with the Gazebo GUI
    ros2 launch plcwright_cell cell.launch.py motion:=moveit           # MoveIt 2 plans every move
    ros2 launch plcwright_cell cell.launch.py sim:=mock                # ros2_control mock hardware, no Gazebo
    ros2 launch plcwright_cell cell.launch.py sim:=none                # kinematic arm only (fastest)
    ros2 launch plcwright_cell cell.launch.py plc:=none                # bring your own PLC (OpenPLC, hardware) on :5020
    ros2 launch plcwright_cell cell.launch.py scenario:=pick_cycle exit_on_done:=true result_dir:=/tmp/cell

Arguments
    sim          gazebo | mock | none          where the arm lives (default gazebo)
    motion       trajectory | moveit           ros2_control trajectories, or MoveIt planning (ignored for sim:=none)
    gui          false | true                  Gazebo GUI (default false = server only, headless)
    plc          plcwright | none              run PLCwright's soft PLC node (default plcwright)
    program      path to a .st file            default: the built-in pick_place_cell example
    scenario     '' | pick_cycle | estop_mid_cycle | ...   play a test scenario and check it
    exit_on_done false | true                  shut everything down when the scenario is finished
    result_dir   directory for result.json + trajectory.csv
    modbus_host / modbus_port                  where the cell's Modbus TCP I/O device listens (127.0.0.1:5020)
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    EmitEvent,
    IncludeLaunchDescription,
    OpaqueFunction,
    RegisterEventHandler,
    TimerAction,
)
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import Command, LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

ARGS = {
    "sim": "gazebo",
    "motion": "trajectory",
    "gui": "false",
    "plc": "plcwright",
    "program": "",
    "scenario": "",
    "exit_on_done": "false",
    "result_dir": "",
    "modbus_host": "127.0.0.1",
    "modbus_port": "5020",
    "scan_ms": "10",
    "startup_timeout_s": "180",
}


def _launch(context):
    a = {k: LaunchConfiguration(k).perform(context) for k in ARGS}
    sim, motion = a["sim"], a["motion"]
    if sim not in ("gazebo", "mock", "none"):
        raise RuntimeError(f"sim must be gazebo, mock or none (got {sim})")
    if motion not in ("trajectory", "moveit"):
        raise RuntimeError(f"motion must be trajectory or moveit (got {motion})")
    gazebo = sim == "gazebo"
    sim_time = gazebo
    desc = get_package_share_directory("plcwright_cell_description")
    controllers = os.path.join(desc, "config", "controllers.yaml")
    xacro_file = os.path.join(desc, "urdf", "cell_arm.urdf.xacro")
    robot_description = ParameterValue(
        Command(["xacro ", xacro_file, f" hardware:={'gazebo' if gazebo else 'mock'}", f" controllers:={controllers}"]),
        value_type=str,
    )
    backend = "kinematic" if sim == "none" else ("moveit" if motion == "moveit" else "ros2_control")
    actions = [
        Node(
            package="robot_state_publisher",
            executable="robot_state_publisher",
            parameters=[{"robot_description": robot_description, "use_sim_time": sim_time}],
            output="log",
        )
    ]

    if gazebo:
        world = os.path.join(desc, "worlds", "cell.sdf")
        if a["gui"] == "true":
            actions.append(
                IncludeLaunchDescription(
                    PythonLaunchDescriptionSource(
                        os.path.join(get_package_share_directory("ros_gz_sim"), "launch", "gz_sim.launch.py")
                    ),
                    launch_arguments={"gz_args": f"-r -v 2 {world}", "on_exit_shutdown": "true"}.items(),
                )
            )
        else:  # headless: the Gazebo server runs inside a ROS node (no GUI, no rendering, clean shutdown)
            actions.append(
                Node(
                    package="ros_gz_sim",
                    executable="gzserver",
                    name="gzserver",
                    parameters=[{"world_sdf_file": world, "use_sim_time": True}],
                    output="log",
                )
            )
        actions.append(
            Node(
                package="ros_gz_sim",
                executable="create",
                arguments=["-world", "cell", "-name", "plcwright_arm", "-topic", "robot_description"],
                output="log",
            )
        )
        actions.append(
            Node(
                package="ros_gz_bridge",
                executable="parameter_bridge",
                arguments=[
                    "/clock@rosgraph_msgs/msg/Clock[gz.msgs.Clock",
                    "/world/cell/create@ros_gz_interfaces/srv/SpawnEntity",
                    "/world/cell/set_pose@ros_gz_interfaces/srv/SetEntityPose",
                ],
                output="log",
            )
        )
    elif sim == "mock":
        actions.append(
            Node(
                package="controller_manager",
                executable="ros2_control_node",
                parameters=[controllers],
                remappings=[("~/robot_description", "/robot_description")],
                output="log",
            )
        )

    if sim != "none":
        for ctrl in ("joint_state_broadcaster", "arm_controller"):
            actions.append(
                Node(
                    package="controller_manager",
                    executable="spawner",
                    arguments=[
                        ctrl,
                        "--controller-manager",
                        "/controller_manager",
                        "--controller-manager-timeout",
                        "120",
                    ],
                    parameters=[{"use_sim_time": sim_time}],
                    output="log",
                )
            )
    if backend == "moveit":
        actions.append(
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(
                    os.path.join(
                        get_package_share_directory("plcwright_cell_moveit_config"), "launch", "move_group.launch.py"
                    )
                ),
                launch_arguments={
                    "hardware": "gazebo" if gazebo else "mock",
                    "use_sim_time": str(sim_time).lower(),
                }.items(),
            )
        )

    cell = Node(
        package="plcwright_cell",
        executable="cell_node",
        name="plcwright_cell",
        output="screen",
        parameters=[
            {
                "use_sim_time": sim_time,
                "motion": backend,
                "scenario": a["scenario"],
                "exit_on_done": a["exit_on_done"] == "true",
                "result_dir": a["result_dir"],
                "modbus_host": a["modbus_host"],
                "modbus_port": int(a["modbus_port"]),
                "scan_ms": int(a["scan_ms"]),
                "gazebo_parts": gazebo,
                "startup_timeout_s": float(a["startup_timeout_s"]),
            }
        ],
    )
    actions.append(cell)
    if a["exit_on_done"] == "true":
        actions.append(RegisterEventHandler(OnProcessExit(target_action=cell, on_exit=[EmitEvent(event=Shutdown())])))
    if a["plc"] == "plcwright":
        actions.append(
            TimerAction(
                period=1.0,
                actions=[
                    Node(
                        package="plcwright_cell",
                        executable="plc_node",
                        name="plcwright_plc",
                        output="screen",
                        parameters=[
                            {
                                "use_sim_time": sim_time,
                                "program": a["program"],
                                "modbus_host": "127.0.0.1" if a["modbus_host"] == "0.0.0.0" else a["modbus_host"],
                                "modbus_port": int(a["modbus_port"]),
                                "scan_ms": int(a["scan_ms"]),
                            }
                        ],
                    )
                ],
            )
        )
    return actions


def generate_launch_description():
    return LaunchDescription(
        [DeclareLaunchArgument(k, default_value=v) for k, v in ARGS.items()] + [OpaqueFunction(function=_launch)]
    )
