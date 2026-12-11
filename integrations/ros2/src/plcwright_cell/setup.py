from glob import glob

from setuptools import find_packages, setup

package_name = "plcwright_cell"

setup(
    name=package_name,
    version="0.3.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/launch", glob("launch/*.launch.py")),
    ],
    install_requires=["setuptools"],
    extras_require={"test": ["pytest"]},
    zip_safe=True,
    maintainer="PLCwright contributors",
    description="PLCwright pick-and-place digital twin (ROS 2 + Gazebo + MoveIt 2)",
    license="Apache-2.0",
    entry_points={
        "console_scripts": [
            "cell_node = plcwright_cell.cell_node:main",
            "plc_node = plcwright_cell.plc_node:main",
            "check_result = plcwright_cell.check_result:main",
        ],
    },
)
