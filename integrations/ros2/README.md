# PLCwright 3D cell - ROS 2 Jazzy + Gazebo Harmonic + MoveIt 2

An **optional** integration that puts a PLCwright Structured Text program in charge of a
realistic robot cell: an infeed conveyor with a photo-eye and colour sensor, and a 4-axis
pick-and-place arm that sorts grey parts into bin A and red parts into bin B.

The PLC program is ordinary IEC 61131-3 ST
([`pick_place_cell.st`](../../src/plcwright/examples/pick_place_cell.st)). Nothing in it knows
about ROS: it reads push-buttons and sensors, drives the conveyor, and runs the robot through
a standard handshake (`ROBOT_ENABLE`, `ROBOT_START` + `ROBOT_JOB`, `READY`, `BUSY`, `DONE`,
`CLEAR`). **The PLC and the cell talk over Modbus TCP**, the same way a real PLC talks to a
remote I/O island. You can therefore run the program in PLCwright's interpreter, in
**OpenPLC**, or later on real hardware, without changing a line of it.

![Gazebo + MoveIt run of the pick cycle](docs/gazebo-moveit-pick-cycle.png)

*A real headless run (Gazebo Harmonic physics + ros2_control + MoveIt 2 planning, Modbus TCP,
real time). Left: the gripper path seen from above. Right: the joint angles measured from
Gazebo, and the PLC I/O. Four parts were picked, sorted by colour and counted, and all checks
passed. This image was made with `scripts/plot_run.py` from the run's `trajectory.csv`.*

## Architecture

```
 PLC (pick_place_cell.st)                         The cell  (Modbus TCP server, port 5020)
 ┌───────────────────────────┐   Modbus TCP   ┌──────────────────────────────────────────────┐
 │ PLCwright soft PLC        │ ─────────────▶ │ VirtualDevice  (plcwright.bridge, core)      │
 │  (plc_node, 10 ms scan)   │   coils / HR   │   register image <-> PickPlaceStation plant  │
 │      - or -               │ ◀───────────── │   conveyor, sensors, parts, RobotController  │
 │ OpenPLC runtime           │   DI / IR      │                    │ ArmDriver                │
 │  (slave device)           │                │   ┌────────────────┼──────────────────┐      │
 └───────────────────────────┘                │   kinematic   ros2_control JTC    MoveIt 2   │
                                              │   (built in)  /arm_controller     move_group │
                                              │                    │                         │
                                              │   Gazebo Harmonic (gz_ros2_control) or mock  │
                                              │   hardware; parts spawned and moved in gz    │
                                              └──────────────────────────────────────────────┘
                                                 cell_node: /cell/io, /cell/status, /cell/hmi
```

* **Why Modbus TCP rather than OPC UA:** every PLC speaks it, including OpenPLC (as "slave
  devices") and cheap hardware such as an ESP32. It is a tiny protocol: PLCwright ships its own
  standard-library client and server with no new dependencies, it is tested against `pymodbus`,
  and it maps 1:1 onto `%IX/%QX/%IW/%QW` addresses. OPC UA is richer, but it would need a
  heavy dependency and OpenPLC has no OPC UA client. The bridge interface (`IOBridge`) leaves
  room for OPC UA or MQTT later.
* **The core stays station-agnostic.** `plcwright.bridge` can back *any* PLCwright station
  with the built-in simulation (`PlantBridge`), a Modbus device (`ModbusBridge`), or this ROS
  cell. The ROS packages only add motion backends (`ArmDriver`) and visualisation. The cell's
  logic (conveyor, sensors, robot state machine, scenario checks) is the same code that
  `plcwright run` tests against, so a program that passes offline passes here too.
* **Lockstep and real time.** In ROS the cell runs in real time on the ROS clock, and Gazebo
  runs at a real-time factor of about 1.0. In plain Python, `--lockstep` makes the device
  advance one tick each time the PLC writes the sync register (HR 1000). That makes a
  two-process Modbus co-simulation bit-exact with the built-in simulator, and the tests
  check this for every safe example.

### Packages

| package | contents |
|---|---|
| `plcwright_cell_msgs` | `IOImage`, `CellStatus` messages and the `HmiCommand` service |
| `plcwright_cell_description` | arm URDF/xacro with `ros2_control` (mock or Gazebo hardware), `cell.sdf` world (conveyor, photo-eye, bins), controller config |
| `plcwright_cell_moveit_config` | SRDF, kinematics (KDL, position-only IK), OMPL, joint limits, `move_group` launch |
| `plcwright_cell` | `cell_node` (Modbus device + ROS interface), `plc_node` (soft PLC), drivers, `cell.launch.py`, `check_result` |

### The I/O map (`plcwright io map pick_place`)

| signal | type | Modbus | OpenPLC | meaning |
|---|---|---|---|---|
| START_PB, STOP_PB, E_STOP, RESET_PB | BOOL | DI 0-3 | %IX100.0-.3 | operator panel |
| PART_AT_PICK, PART_RED | BOOL | DI 4-5 | %IX100.4-.5 | photo-eye at the end stop; colour sensor |
| ROBOT_READY, ROBOT_BUSY, ROBOT_DONE | BOOL | DI 6-8 | %IX100.6-%IX101.0 | robot handshake |
| ROBOT_CLEAR, PART_GRIPPED | BOOL | DI 9-10 | %IX101.1-.2 | arm outside the conveyor zone; part in gripper |
| CONVEYOR, ROBOT_ENABLE, ROBOT_START | BOOL | coil 0-2 | %QX100.0-.2 | motor; drive enable (FALSE halts); job request |
| RUN_LAMP, FAULT_LAMP | BOOL | coil 3-4 | %QX100.3-.4 | lamps |
| ROBOT_JOB, PART_COUNT | INT | HR 0-1 | %QW100-101 | 1 = bin A, 2 = bin B; parts placed |
| (sync) | INT | HR 1000 | | lockstep tick counter (optional) |

### Scenarios (checked automatically)

* `pick_cycle`: four parts (grey, red, grey, red) arrive every 4 s. Every part must land in the
  right bin. The belt must never move while the arm is in the pick zone. There must be no empty
  picks. The robot must end homed. `PART_COUNT` must reach 4.
* `estop_mid_cycle`: E-STOP while the arm is moving. All outputs must drop within one scan. The
  arm must stop dead (less than 0.005 rad of motion while E-STOP is active). The robot must not
  restart before START. The interrupted part must still end up in the right bin.
* The standard PLCwright suite (start/stop, E-STOP, reset) is also available.

## Running it

### Docker (simplest)

```bash
# from the repository root
docker build -f integrations/ros2/Dockerfile -t plcwright-cell .
docker run --rm plcwright-cell                                     # Gazebo + MoveIt, pick_cycle
docker run --rm plcwright-cell sim:=gazebo scenario:=estop_mid_cycle exit_on_done:=true
```

A dev container is in [`.devcontainer/`](.devcontainer/devcontainer.json).

### Native ROS 2 Jazzy (Ubuntu 24.04) or RoboStack

```bash
# Ubuntu: from the repository root
sudo apt install python3-pip && pip install --break-system-packages -e .
cd integrations/ros2
rosdep install --from-paths src --ignore-src -y
colcon build && source install/setup.bash

# no root / no Ubuntu: RoboStack (conda-forge)
micromamba create -n plcwright-cell -f integrations/ros2/environment.yml
```

```bash
# Headless smoke test: launch, play a scenario, check the result (exit code 0 = PASS)
scripts/smoke.sh /tmp/cell sim:=gazebo motion:=moveit scenario:=pick_cycle

# Interactive: Gazebo GUI, then drive the panel yourself
ros2 launch plcwright_cell cell.launch.py sim:=gazebo gui:=true
ros2 service call /cell/hmi plcwright_cell_msgs/srv/HmiCommand "{action: press, name: START_PB}"
ros2 service call /cell/hmi plcwright_cell_msgs/srv/HmiCommand "{action: event, name: part, value: 'red=true'}"
ros2 service call /cell/hmi plcwright_cell_msgs/srv/HmiCommand "{action: set, name: E_STOP, value: '1'}"
ros2 topic echo /cell/status        # robot state, parts, bins, conveyor
ros2 topic echo /cell/io            # the full I/O image
```

Launch arguments:

| arg | values (default first) | |
|---|---|---|
| `sim` | `gazebo`, `mock`, `none` | Gazebo Harmonic physics, ros2_control mock hardware, or built-in kinematics only |
| `motion` | `trajectory`, `moveit` | JointTrajectoryController directly, or plan every move with MoveIt 2 (OMPL) |
| `plc` | `plcwright`, `none` | run the soft PLC, or leave the Modbus device for an external PLC |
| `program` | path to a `.st` file | default `pick_place_cell.st` |
| `scenario` | `pick_cycle`, `estop_mid_cycle`, ... | play and check a scenario (empty = free running) |
| `exit_on_done`, `result_dir` | | write `result.json` and `trajectory.csv`, then shut down |
| `modbus_host`, `modbus_port` | `127.0.0.1`, `5020` | where the cell's Modbus server listens |
| `gui` | `false`, `true` | Gazebo GUI |

### With OpenPLC instead of the PLCwright soft PLC

```bash
plcwright io openplc src/plcwright/examples/pick_place_cell.st --station pick_place -o cell_openplc.st
ros2 launch plcwright_cell cell.launch.py plc:=none modbus_host:=0.0.0.0
```

Upload `cell_openplc.st` to OpenPLC. The export converts the program's inputs and outputs to
located variables (`%IX100.0` and so on) and adds the CONFIGURATION, and it compiles with
matiec. Then add a slave device: *Generic Modbus TCP device* at your cell's IP, port 5020,
with discrete inputs start 0 size 11, coils start 0 size 5, holding registers (write) start 0
size 2. OpenPLC maps slave devices from `%IX100.0`/`%QX100.0`/`%QW100` onwards, which matches
the export.

Without ROS at all, the same cell runs as a plain Modbus device:
`plcwright io serve pick_place --scenario pick_cycle`.

## What has been verified, and where

| check | where |
|---|---|
| `colcon build` of all 4 packages; `colcon test` (URDF forward kinematics = PLCwright `fk`, limits, SRDF, world layout) | dev box (RoboStack Jazzy) and CI (`ros:jazzy` container) |
| `pick_cycle` PASS with `sim:=none`, `sim:=mock` (trajectory and MoveIt), `sim:=gazebo` (trajectory and MoveIt) | dev box (all six configurations in parallel; RTF 0.96-1.0) and CI matrix |
| `estop_mid_cycle` PASS in Gazebo (arm moved 0.0008 rad during E-STOP) | dev box and CI |
| Modbus server/client against `pymodbus`; bit-exact lockstep co-simulation for every safe example; OpenPLC export compiles with matiec | core test suite (`tests/test_bridge.py`), CI |
| A real OpenPLC runtime driving the cell | **not yet** (the export compiles with matiec, OpenPLC's own compiler, but the runtime itself was not run) |

## Limitations

* Parts are moved kinematically: they are spawned as static models in Gazebo and follow the
  belt or gripper through `set_pose`. There is no physics grasp. The arm itself is fully
  simulated (gz_ros2_control position joints).
* The photo-eye and colour sensor are evaluated by the cell model, not by Gazebo sensors. There
  is no camera rendering, so Gazebo needs no GPU.
* The arm is a generic 4-axis RRRR arm (yaw + three pitch joints, tool pointing down), not a
  vendor model.
* Only Modbus TCP is implemented. OPC UA and MQTT would be new `IOBridge` implementations.
