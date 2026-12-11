"""The 3D cell must match PLCwright's cell model: URDF kinematics, limits, home pose, SRDF, world layout."""

import math
import os
import random
import xml.etree.ElementTree as ET

import pytest
from plcwright_cell.scene import BINS, OBSTACLES, part_poses

from plcwright.cell.arm import ARM, HOME, LAYOUT, fk

HERE = os.path.dirname(__file__)
SRC = os.path.abspath(os.path.join(HERE, "..", ".."))
XACRO = os.path.join(SRC, "plcwright_cell_description", "urdf", "cell_arm.urdf.xacro")
WORLD = os.path.join(SRC, "plcwright_cell_description", "worlds", "cell.sdf")
SRDF = os.path.join(SRC, "plcwright_cell_moveit_config", "config", "plcwright_cell_arm.srdf")
JOINTS = ("joint_1", "joint_2", "joint_3", "joint_4")


@pytest.fixture(scope="module")
def urdf():
    xacro = pytest.importorskip("xacro")
    doc = xacro.process_file(XACRO, mappings={"hardware": "mock"})
    return ET.fromstring(doc.toxml())


def _rot(axis, a):
    x, y, z = axis
    c, s, t = math.cos(a), math.sin(a), 1 - math.cos(a)
    return [
        [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
        [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
        [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
    ]


def _mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _apply(m, v):
    return [sum(m[i][k] * v[k] for k in range(3)) for i in range(3)]


def urdf_fk(root, q):
    joints = {j.get("name"): j for j in root.findall("joint")}
    by_parent = {j.find("parent").get("link"): j for j in joints.values()}
    pos, rot, link = [0.0, 0.0, 0.0], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "world"
    while link in by_parent:
        j = by_parent[link]
        o = j.find("origin")
        xyz = [float(v) for v in (o.get("xyz") if o is not None else "0 0 0").split()]
        assert o is None or o.get("rpy") in (None, "0 0 0")
        pos = [p + d for p, d in zip(pos, _apply(rot, xyz))]
        if j.get("type") == "revolute":
            axis = [float(v) for v in j.find("axis").get("xyz").split()]
            rot = _mul(rot, _rot(axis, q[JOINTS.index(j.get("name"))]))
        link = j.find("child").get("link")
    assert link == "tool0"
    return pos


def test_urdf_kinematics_match_plcwright(urdf):
    rng = random.Random(7)
    for _ in range(50):
        q = [rng.uniform(lo, hi) for lo, hi in ARM.limits]
        assert urdf_fk(urdf, q) == pytest.approx(list(fk(q)), abs=1e-9)


def test_urdf_limits_and_home(urdf):
    joints = {j.get("name"): j for j in urdf.findall("joint")}
    for i, name in enumerate(JOINTS):
        lim = joints[name].find("limit")
        assert float(lim.get("lower")) == pytest.approx(ARM.limits[i][0], abs=1e-6)
        assert float(lim.get("upper")) == pytest.approx(ARM.limits[i][1], abs=1e-6)
        assert float(lim.get("velocity")) == pytest.approx(ARM.max_velocity[i])
    init = {
        j.get("name"): float(j.find("state_interface/param[@name='initial_value']").text)
        for j in urdf.findall("ros2_control/joint")
    }
    assert [init[j] for j in JOINTS] == pytest.approx(list(HOME), abs=1e-6)


def test_srdf_home_matches():
    root = ET.parse(SRDF).getroot()
    home = {j.get("name"): float(j.get("value")) for j in root.find("group_state[@name='home']")}
    assert [home[j] for j in JOINTS] == pytest.approx(list(HOME), abs=1e-6)


def test_world_layout_matches():
    w = ET.parse(WORLD).getroot().find("world")
    models = {
        m.get("name"): [float(v) for v in m.find("pose").text.split()]
        for m in w.findall("model")
        if m.find("pose") is not None
    }
    for name, (x, y) in BINS.items():
        assert models[name][:2] == pytest.approx([x, y])
    conv = models["conveyor"]
    assert conv[1] == pytest.approx(LAYOUT.belt_y)
    assert conv[0] - 0.5 == pytest.approx(LAYOUT.belt_start_x - 0.05)  # 1 m belt, infeed 5 cm before the first part
    belt = next(v for v in w.iter("visual") if v.get("name") == "belt")
    z, h = float(belt.find("pose").text.split()[2]), float(belt.find("geometry/box/size").text.split()[2])
    assert z + h / 2 == pytest.approx(LAYOUT.belt_z)
    obstacles = {n: c for n, c, _ in OBSTACLES}
    assert obstacles["conveyor"][:2] == pytest.approx(conv[:2])


def test_part_poses():
    state = {
        "parts": [[3, -0.4, True]],
        "held": 2,
        "tip": [0.1, 0.2, 0.5],
        "bin_a": [1, 4, 5, 6, 7],
        "bin_b": [],
    }
    poses = part_poses(state)
    half = LAYOUT.part_size / 2
    assert poses[3] == pytest.approx((-0.4, LAYOUT.belt_y, LAYOUT.belt_z + half))
    assert poses[2] == pytest.approx((0.1, 0.2, 0.5 - half))
    assert poses[7][2] == pytest.approx(0.01 + half + LAYOUT.part_size)  # fifth part: second layer
    assert {round(poses[i][0], 3) for i in (1, 4)} == {0.405, 0.495}
