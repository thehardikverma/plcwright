"""Soft-PLC node: runs a PLCwright Structured Text program against a Modbus TCP I/O device.

Scans are paced by the ROS clock, so with ``use_sim_time`` the PLC's timers run on Gazebo time,
exactly like the plant. Equivalent to ``plcwright io run FILE --modbus HOST:PORT`` but inside the ROS
graph. To use OpenPLC (or a hardware PLC) instead, start the cell with ``plc:=none`` and point the PLC
at the cell's Modbus port (see integrations/ros2/README.md).
"""

from __future__ import annotations

from pathlib import Path

import rclpy
from plcwright_cell_msgs.msg import IOImage
from rclpy.node import Node

from plcwright.bridge import IOMap, ModbusBridge, ModbusError, SoftPLC
from plcwright.examples import get_example
from plcwright.st import parse
from plcwright.st.interpreter import STRuntimeError
from plcwright.stations import get_station


class PlcNode(Node):
    def __init__(self) -> None:
        super().__init__("plcwright_plc")
        p = self.declare_parameter
        program = str(p("program", "").value)
        station = get_station(str(p("station", "pick_place").value))
        host = str(p("modbus_host", "127.0.0.1").value)
        port = int(p("modbus_port", 5020).value)
        scan_ms = int(p("scan_ms", 10).value)
        source = Path(program).read_text(encoding="utf-8") if program else get_example("pick_place_cell").code
        self.prog = parse(source)
        self.bridge = ModbusBridge(IOMap.for_station(station), host, port)
        self.plc = SoftPLC(self.prog, self.bridge, station, scan_ms)
        self.pub = self.create_publisher(IOImage, "/plc/outputs", 10)
        self.connected = False
        self.faulted = False
        self._errors = 0
        self.create_timer(scan_ms / 1000, self._scan)
        self.get_logger().info(
            f"soft PLC {self.prog.name} ({program or 'built-in example pick_place_cell'}) -> modbus://{host}:{port}, "
            f"scan {scan_ms} ms"
        )

    def _scan(self) -> None:
        if self.faulted:
            return
        try:
            out = self.plc.scan()
        except ModbusError as e:
            self._errors += 1
            if self.connected or self._errors % 50 == 1:
                self.get_logger().warning(f"I/O device not reachable ({e}); retrying")
            self.connected = False
            return
        except STRuntimeError as e:  # a real PLC would go to STOP with a fault
            self.faulted = True
            self.get_logger().error(f"PLC fault, program stopped: {e}")
            return
        if not self.connected:
            self.connected = True
            self.get_logger().info("connected to the I/O device, PLC in RUN")
        if self.plc.stats.scans % 5 == 0:
            msg = IOImage(names=list(out), values=[float(v) for v in out.values()], plant_time=self.plc.t_ms / 1000)
            msg.stamp = self.get_clock().now().to_msg()
            self.pub.publish(msg)


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=args)
    node = PlcNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.bridge.close()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
