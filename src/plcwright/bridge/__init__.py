"""I/O bridges: connect a PLC program to a machine, whether simulated, a 3D digital twin or hardware.

``IOBridge`` is the scan boundary (read inputs, write outputs, advance). Implementations:

* :class:`PlantBridge` - the station's built-in Python plant, lockstep.
* :class:`MemoryBridge` - a plain in-memory I/O image (tests, forcing).
* :class:`ModbusBridge` - a Modbus TCP I/O device: ``plcwright io serve``, the ROS 2 / Gazebo cell in
  ``integrations/ros2``, an ESP32 remote-I/O board or a real I/O island.

:class:`SoftPLC` runs a program against any bridge; :class:`VirtualDevice` serves a simulated station
over Modbus TCP so that *any* PLC (including OpenPLC) can be commissioned against it.
"""

from .base import IOBridge, IOBridgeError, MemoryBridge, PlantBridge
from .device import VirtualDevice, station_scenario
from .iomap import IOMap, IOPoint
from .modbus import ModbusBridge, ModbusClient, ModbusError, ModbusServer, RegisterImage
from .openplc import export_openplc
from .runtime import RunStats, SoftPLC, identity_binding

__all__ = [
    "IOBridge",
    "IOBridgeError",
    "IOMap",
    "IOPoint",
    "MemoryBridge",
    "ModbusBridge",
    "ModbusClient",
    "ModbusError",
    "ModbusServer",
    "PlantBridge",
    "RegisterImage",
    "RunStats",
    "SoftPLC",
    "VirtualDevice",
    "export_openplc",
    "identity_binding",
    "station_scenario",
]
