# Simulated stations

Run `plcwright stations --io <id>` to print a station's I/O contract as a
ready-to-paste `VAR_INPUT`/`VAR_OUTPUT` block. Common aliases are accepted
(e.g. `CONVEYOR_MOTOR` for `MOTOR`, `ESTOP` for `E_STOP`).

## `conveyor` – Conveyor station

Belt at 0.5 m/s; photo-eye `BOX_SENSOR` 0.5 m from the infeed, reject gate
(`DIVERTER`) at 1.0 m, belt end at 1.6 m. Boxes are 0.2 m long; tall boxes
also trigger `TALL_SENSOR`.

Scenarios: power-up, start/stop, emergency stop (incl. no auto-restart),
START ignored during E-STOP, STOP dominance, plus – depending on the program –
box pause (duration from the task text or the timer preset), three-box flow,
sorting (tall boxes diverted) and batch counting.

## `tank` – Tank level control

Level 0–100 %. Pump adds 6 %/s; the process draws 2–3 %/s. Switches:
`LEVEL_LOW` ≥ 20 %, `LEVEL_HIGH` ≥ 80 %, independent `LEVEL_HH` ≥ 95 %;
analog `LEVEL_PCT`.

Scenarios: standard safety suite, 90 s of automatic level control
(no overflow/dry run, pump cycles), and a failed `LEVEL_HIGH` switch where
`LEVEL_HH` must stop the pump and raise `ALARM`.

## `traffic` – Pedestrian crossing

Car lamps `CAR_RED/YELLOW/GREEN`, pedestrian lamps `PED_RED/GREEN`,
`PED_BUTTON`, `FAULT` (flashing-yellow mode).

Scenarios: idle (cars keep green, exactly one car lamp), pedestrian request
(walk within 15 s for ≥ 4 s, ≥ 1 s all-red both ways, cars get green back),
fault (no green lamps, yellow flashes). Interlocks are checked throughout.

## `star_delta` – Star-delta motor starter

Contactors `MAIN_K`, `STAR_K`, `DELTA_K`; `OVERLOAD` relay input. The plant
models motor speed and flags a short circuit if star and delta overlap.

Scenarios: standard safety suite, star→delta changeover (star time from the
task or timer preset, 30–500 ms dead-time), overload trip (all contactors
drop, no auto-restart).
