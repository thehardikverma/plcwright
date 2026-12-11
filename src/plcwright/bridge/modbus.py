"""A small, dependency-free Modbus TCP server and client (standard library only).

Implements the function codes a PLC and a remote-I/O device actually use:
01 read coils, 02 read discrete inputs, 03 read holding registers, 04 read input registers,
05 write single coil, 06 write single register, 15 write multiple coils, 16 write multiple registers.
Interoperability with pymodbus is covered by the test suite.
"""

from __future__ import annotations

import contextlib
import socket
import socketserver
import struct
import threading
from collections.abc import Callable, Mapping
from typing import Any

from .base import IOBridge, IOBridgeError
from .iomap import IOMap

MAX_READ_BITS = 2000
MAX_READ_REGS = 125
MAX_WRITE_BITS = 1968
MAX_WRITE_REGS = 123

ILLEGAL_FUNCTION = 1
ILLEGAL_ADDRESS = 2
ILLEGAL_VALUE = 3
DEVICE_FAILURE = 4


class ModbusError(IOBridgeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------------ data model
class RegisterImage:
    """The four Modbus tables of a device, guarded by one lock.

    ``on_write(area, start, count)`` is called (with the lock held) after a client writes coils
    (``"coil"``) or holding registers (``"hr"``)."""

    def __init__(self, coils: int = 0, discrete_inputs: int = 0, holding: int = 0, input_registers: int = 0):
        self.tables: dict[str, list[int]] = {
            "coil": [0] * coils,
            "di": [0] * discrete_inputs,
            "hr": [0] * holding,
            "ir": [0] * input_registers,
        }
        self.lock = threading.RLock()
        self.on_write: Callable[[str, int, int], None] | None = None

    @classmethod
    def for_map(cls, iomap: IOMap) -> RegisterImage:
        return cls(
            coils=iomap.size("coil"),
            discrete_inputs=iomap.size("di"),
            holding=max(iomap.size("hr"), iomap.sync_register + 1),
            input_registers=iomap.size("ir"),
        )

    def get(self, area: str, start: int, count: int) -> list[int]:
        with self.lock:
            t = self.tables[area]
            if start < 0 or count < 1 or start + count > len(t):
                raise ModbusError(f"{area} {start}..{start + count - 1} is outside the device image", ILLEGAL_ADDRESS)
            return t[start : start + count]

    def set(self, area: str, start: int, values: list[int], notify: bool = False) -> None:
        with self.lock:
            t = self.tables[area]
            if start < 0 or start + len(values) > len(t):
                raise ModbusError(
                    f"{area} {start}..{start + len(values) - 1} is outside the device image", ILLEGAL_ADDRESS
                )
            t[start : start + len(values)] = values
            if notify and self.on_write:
                self.on_write(area, start, len(values))


# ------------------------------------------------------------------ PDU helpers
def _pack_bits(bits: list[int]) -> bytes:
    out = bytearray((len(bits) + 7) // 8)
    for i, b in enumerate(bits):
        if b:
            out[i // 8] |= 1 << (i % 8)
    return bytes(out)


def _unpack_bits(data: bytes, count: int) -> list[int]:
    return [(data[i // 8] >> (i % 8)) & 1 for i in range(count)]


def handle_pdu(image: RegisterImage, pdu: bytes) -> bytes:
    """Execute one request PDU against ``image`` and return the response PDU."""
    if not pdu:
        raise ModbusError("empty request", ILLEGAL_VALUE)
    fc = pdu[0]
    try:
        if fc in (1, 2, 3, 4):
            start, count = struct.unpack(">HH", pdu[1:5])
            if fc in (1, 2):
                if not 1 <= count <= MAX_READ_BITS:
                    raise ModbusError("bad quantity", ILLEGAL_VALUE)
                data = _pack_bits(image.get("coil" if fc == 1 else "di", start, count))
            else:
                if not 1 <= count <= MAX_READ_REGS:
                    raise ModbusError("bad quantity", ILLEGAL_VALUE)
                regs = image.get("hr" if fc == 3 else "ir", start, count)
                data = struct.pack(f">{count}H", *regs)
            return bytes([fc, len(data)]) + data
        if fc == 5:
            addr, value = struct.unpack(">HH", pdu[1:5])
            if value not in (0x0000, 0xFF00):
                raise ModbusError("coil value must be 0x0000 or 0xFF00", ILLEGAL_VALUE)
            image.set("coil", addr, [1 if value else 0], notify=True)
            return pdu[:5]
        if fc == 6:
            addr, value = struct.unpack(">HH", pdu[1:5])
            image.set("hr", addr, [value], notify=True)
            return pdu[:5]
        if fc == 15:
            start, count, nbytes = struct.unpack(">HHB", pdu[1:6])
            if not 1 <= count <= MAX_WRITE_BITS or nbytes != (count + 7) // 8 or len(pdu) < 6 + nbytes:
                raise ModbusError("bad quantity", ILLEGAL_VALUE)
            image.set("coil", start, _unpack_bits(pdu[6 : 6 + nbytes], count), notify=True)
            return pdu[:5]
        if fc == 16:
            start, count, nbytes = struct.unpack(">HHB", pdu[1:6])
            if not 1 <= count <= MAX_WRITE_REGS or nbytes != 2 * count or len(pdu) < 6 + nbytes:
                raise ModbusError("bad quantity", ILLEGAL_VALUE)
            image.set("hr", start, list(struct.unpack(f">{count}H", pdu[6 : 6 + nbytes])), notify=True)
            return pdu[:5]
    except struct.error:
        return bytes([fc | 0x80, ILLEGAL_VALUE])
    except ModbusError as e:
        return bytes([fc | 0x80, e.code or DEVICE_FAILURE])
    except Exception:  # a failing device hook must not kill the connection
        return bytes([fc | 0x80, DEVICE_FAILURE])
    return bytes([fc | 0x80, ILLEGAL_FUNCTION])


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("connection closed")
        buf += chunk
    return bytes(buf)


# ------------------------------------------------------------------ server
class _Handler(socketserver.BaseRequestHandler):
    server: ModbusServer

    def handle(self) -> None:
        sock: socket.socket = self.request
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        with contextlib.suppress(ConnectionError, OSError):
            while True:
                tid, proto, length, unit = struct.unpack(">HHHB", _recv_exact(sock, 7))
                if length < 2 or length > 256:
                    return
                pdu = _recv_exact(sock, length - 1)
                if proto != 0:
                    return
                resp = handle_pdu(self.server.image, pdu)
                sock.sendall(struct.pack(">HHHB", tid, 0, len(resp) + 1, unit) + resp)


class ModbusServer(socketserver.ThreadingTCPServer):
    """Modbus TCP server exposing a :class:`RegisterImage`. Use port 0 to pick a free port."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, image: RegisterImage, host: str = "127.0.0.1", port: int = 5020):
        self.image = image
        super().__init__((host, port), _Handler)
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def start(self) -> ModbusServer:
        self._thread = threading.Thread(target=self.serve_forever, name="modbus-server", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
        if self._thread:
            self._thread.join(timeout=2)


# ------------------------------------------------------------------ client
class ModbusClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 502, unit: int = 1, timeout: float = 2.0):
        self.host, self.port, self.unit, self.timeout = host, port, unit, timeout
        self._sock: socket.socket | None = None
        self._tid = 0
        self._lock = threading.Lock()

    def connect(self) -> None:
        if self._sock is None:
            try:
                s = socket.create_connection((self.host, self.port), timeout=self.timeout)
            except OSError as e:
                raise ModbusError(f"cannot reach Modbus device at {self.host}:{self.port}: {e}") from e
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._sock = s

    def close(self) -> None:
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
            self._sock = None

    def request(self, pdu: bytes) -> bytes:
        with self._lock:
            for attempt in (1, 2):  # one transparent reconnect (device restarted, idle timeout ...)
                self.connect()
                assert self._sock is not None
                self._tid = (self._tid + 1) & 0xFFFF
                try:
                    self._sock.sendall(struct.pack(">HHHB", self._tid, 0, len(pdu) + 1, self.unit) + pdu)
                    while True:
                        tid, _, length, _ = struct.unpack(">HHHB", _recv_exact(self._sock, 7))
                        resp = _recv_exact(self._sock, length - 1)
                        if tid == self._tid:
                            break
                except (OSError, ConnectionError) as e:
                    self.close()
                    if attempt == 2:
                        raise ModbusError(f"Modbus device {self.host}:{self.port} stopped answering: {e}") from e
                    continue
                if resp[0] & 0x80:
                    code = resp[1] if len(resp) > 1 else 0
                    raise ModbusError(f"Modbus exception {code} for function {pdu[0]}", code)
                return resp
        raise ModbusError("unreachable")  # pragma: no cover

    def _read(self, fc: int, start: int, count: int) -> bytes:
        return self.request(struct.pack(">BHH", fc, start, count))[2:]

    def read_coils(self, start: int, count: int) -> list[bool]:
        return [bool(b) for b in _unpack_bits(self._read(1, start, count), count)]

    def read_discrete_inputs(self, start: int, count: int) -> list[bool]:
        return [bool(b) for b in _unpack_bits(self._read(2, start, count), count)]

    def read_holding_registers(self, start: int, count: int) -> list[int]:
        return list(struct.unpack(f">{count}H", self._read(3, start, count)))

    def read_input_registers(self, start: int, count: int) -> list[int]:
        return list(struct.unpack(f">{count}H", self._read(4, start, count)))

    def write_coil(self, addr: int, value: bool) -> None:
        self.request(struct.pack(">BHH", 5, addr, 0xFF00 if value else 0))

    def write_register(self, addr: int, value: int) -> None:
        self.request(struct.pack(">BHH", 6, addr, value & 0xFFFF))

    def write_coils(self, start: int, values: list[bool]) -> None:
        data = _pack_bits([1 if v else 0 for v in values])
        self.request(struct.pack(">BHHB", 15, start, len(values), len(data)) + data)

    def write_registers(self, start: int, values: list[int]) -> None:
        self.request(struct.pack(f">BHHB{len(values)}H", 16, start, len(values), 2 * len(values), *values))

    def __enter__(self) -> ModbusClient:
        self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ------------------------------------------------------------------ bridge
class ModbusBridge(IOBridge):
    """PLC side of a Modbus TCP I/O device (the PLC is the client / master).

    With ``lockstep=True`` every :meth:`advance` writes an incrementing counter to the device's sync
    holding register, and a PLCwright virtual device moves its plant by exactly one scan before it
    answers. That turns a TCP co-simulation into a reproducible one. Real devices simply ignore it
    (leave ``lockstep`` off for them)."""

    def __init__(self, iomap: IOMap, host: str = "127.0.0.1", port: int = 5020, unit: int = 1, lockstep: bool = False):
        self.iomap = iomap
        self.client = ModbusClient(host, port, unit)
        self.lockstep = lockstep
        self._tick = 0
        self._sizes = {a: iomap.size(a) for a in ("di", "ir", "coil", "hr")}

    def open(self) -> None:
        self.client.connect()

    def close(self) -> None:
        self.client.close()

    def read_inputs(self) -> dict[str, Any]:
        raw: dict[str, list[int]] = {}
        n = self._sizes["di"]
        raw["di"] = [int(b) for b in self.client.read_discrete_inputs(0, n)] if n else []
        n = self._sizes["ir"]
        raw["ir"] = self.client.read_input_registers(0, n) if n else []
        return {p.signal: p.decode(raw[p.area][p.index]) for p in self.iomap.inputs}

    def write_outputs(self, outputs: Mapping[str, Any]) -> None:
        """Write the outputs the program drives, in as few contiguous block writes as possible.

        Outputs the program does not drive are never written, so the device keeps its own default
        for them (an unwired coil), exactly like the built-in simulator."""
        for area in ("coil", "hr"):
            pts = sorted(
                (p for p in self.iomap.outputs if p.area == area and p.signal in outputs), key=lambda p: p.index
            )
            run: list[int] = []
            start = -1
            for p in pts:
                if run and p.index != start + len(run):
                    self._write(area, start, run)
                    run = []
                if not run:
                    start = p.index
                run.append(p.encode(outputs[p.signal]))
            if run:
                self._write(area, start, run)

    def _write(self, area: str, start: int, values: list[int]) -> None:
        if area == "coil":
            self.client.write_coils(start, [bool(v) for v in values])
        else:
            self.client.write_registers(start, values)

    def advance(self, dt_ms: int) -> None:
        if self.lockstep:
            self._tick = (self._tick + 1) & 0xFFFF
            self.client.write_register(self.iomap.sync_register, self._tick)
