# syntax=docker/dockerfile:1
# PLCwright 3D cell: ROS 2 Jazzy + Gazebo Harmonic + MoveIt 2, headless by default.
# Build from the REPOSITORY ROOT (the image also installs the plcwright core):
#   docker build -f integrations/ros2/Dockerfile -t plcwright-cell .
#   docker run --rm plcwright-cell                                    # Gazebo + MoveIt, pick_cycle, PASS/FAIL
#   docker run --rm plcwright-cell sim:=gazebo scenario:=estop_mid_cycle
#   docker run --rm -p 5020:5020 plcwright-cell plc:=none modbus_host:=0.0.0.0 exit_on_done:=false   # external PLC
FROM ros:jazzy-ros-base

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /ws
# Dependencies first (cached): rosdep reads the package.xml files.
COPY integrations/ros2/src/plcwright_cell_msgs/package.xml src/plcwright_cell_msgs/package.xml
COPY integrations/ros2/src/plcwright_cell_description/package.xml src/plcwright_cell_description/package.xml
COPY integrations/ros2/src/plcwright_cell_moveit_config/package.xml src/plcwright_cell_moveit_config/package.xml
COPY integrations/ros2/src/plcwright_cell/package.xml src/plcwright_cell/package.xml
RUN apt-get update \
    && rosdep update --rosdistro jazzy \
    && rosdep install --from-paths src --ignore-src -y --rosdistro jazzy \
    && apt-get install -y --no-install-recommends python3-pip python3-matplotlib \
    && rm -rf /var/lib/apt/lists/*

# PLCwright core (pure standard library, no dependencies).
COPY pyproject.toml README.md LICENSE NOTICE /opt/plcwright/
COPY src /opt/plcwright/src
RUN pip install --no-cache-dir --break-system-packages /opt/plcwright

COPY integrations/ros2/src src
COPY integrations/ros2/scripts scripts
RUN . /opt/ros/jazzy/setup.sh && colcon build --event-handlers console_direct- \
    && rm -rf build log \
    && printf '#!/bin/bash\nset -e\nsource /opt/ros/jazzy/setup.bash\nsource /ws/install/setup.bash\nexec "$@"\n' > /entrypoint.sh \
    && chmod +x /entrypoint.sh

ENV ROS_DOMAIN_ID=0
ENTRYPOINT ["/entrypoint.sh", "ros2", "launch", "plcwright_cell", "cell.launch.py"]
CMD ["sim:=gazebo", "motion:=moveit", "scenario:=pick_cycle", "exit_on_done:=true", "result_dir:=/ws/results"]
