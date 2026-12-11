# I/O bridge: run a program against a simulation, a Modbus device or real hardware

`plcwright.bridge` separates the PLC program from whatever provides its inputs and outputs.
Each PLCwright station can be backed by:

| bridge | what is on the other side |
|---|---|
| `PlantBridge` | the built-in simulated plant (what `plcwright run` uses) |
| `ModbusBridge` | any Modbus TCP device: `plcwright io serve`, the [ROS 2 / Gazebo cell](https://github.com/thehardikverma/plcwright/tree/main/integrations/ros2), an ESP32, a remote I/O island |
| `MemoryBridge` | a dictionary (tests, custom glue) |

A `SoftPLC` runs a program's scan cycle (read inputs, execute, write outputs) against any bridge.
A `VirtualDevice` turns a station's simulated plant into a Modbus TCP server, so another PLC
(PLCwright, OpenPLC, a real one) can drive it over the network.

## Address map

`plcwright io map <station>` prints the map. It is derived from the station definition:
BOOL inputs become discrete inputs, BOOL outputs become coils, and numeric inputs and outputs
become input and holding registers. REAL values are scaled by 100. The OpenPLC column follows
OpenPLC's slave-device convention (`%IX100.0`, `%QX100.0`, `%IW100`, `%QW100`). Pass
`--json` to get an editable map and `--map FILE` to use your own.

## Commands

```bash
plcwright io map tank_level                      # the address map
plcwright io serve pick_place --scenario pick_cycle --lockstep --result cell.json
plcwright io run my_program.st --station pick_place --modbus 127.0.0.1:5020 --lockstep
plcwright io run my_program.st --station tank_level --press START_PB@0.5 --duration 20
plcwright io openplc my_program.st --station pick_place -o openplc.st
```

* `--lockstep`: the device advances one scan each time the PLC writes the sync register
  (holding register 1000). Two processes connected over TCP then give the same result as the
  in-process simulator, bit for bit, and run faster than real time.
* Without `--lockstep`, both sides run on the wall clock, the way a real PLC and a real machine
  do. A scenario's clock starts when the first PLC connects.
* `io openplc` rewrites `VAR_INPUT` / `VAR_OUTPUT` into located variables in a `VAR` block,
  adds conversions for REAL and inverted signals, and appends a `CONFIGURATION`. The output
  compiles with matiec, OpenPLC's compiler.

The Modbus implementation (function codes 1-6, 15 and 16) is pure standard library and is
tested against `pymodbus`.
