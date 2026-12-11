# Lab features: prove, chaos, mcp

Three optional commands that go beyond "it compiles and the scenarios pass". All of them are pure
Python with no extra dependencies, and they work offline. The ranked idea list and the research behind
them are in [../IDEAS.md](../IDEAS.md).

## `plcwright prove`: formal safety proofs

```bash
plcwright prove my_program.st            # station rules, auto-detected station
plcwright prove star_delta               # built-in example by id (alias: plcwright verify)
plcwright prove p.st --prop "E_STOP -> NOT MOTOR" --spec "MOTOR and DIVERTER must never be on together"
plcwright prove p.st --reach "DIVERTER AND NOT MOTOR" --witness
```

The checker explores **every** reachable state of the program, under **every** combination of input
values at every scan and every possible timer outcome. Results:

- **PROVED**: the full state space was explored, so the property holds for any input sequence, any
  timer preset and any scan time;
- **BOUNDED**: no violation up to the explored depth (for example a counter that can count forever);
- **VIOLATED**: a *shortest* input sequence that breaks the property, replayed on the real timed
  interpreter (`timed replay reproduces it at t = 2010 ms`) or marked as depending on a timer race the
  real presets may not allow.

Station rules are added automatically from the station metadata: E-STOP (or FAULT) de-energises every
safe output, interlocked outputs are never ON together, STOP dominates START, and run outputs never
come on without a START since power-up and since the last stop, e-stop or trip. A reachability check
(`MOTOR can turn ON`) makes sure that a proof is not vacuous, and outputs that can never turn ON are
reported as dead.

**Property language:** any ST boolean expression over program variables, plus `A -> B` (implies),
`PREV(x)`, `RISE(x)`, `FALL(x)`, `EVER(x)` and `SINCE(a, b)` (a happened since b last happened).
Properties are checked after every scan.

**Plain-English specs (offline):** for example "A and B must never be on together", "when E_STOP is
pressed, MOTOR must be off", "MOTOR must never run while E_STOP is pressed", "MOTOR may only run after
START_PB since the last STOP_PB", "PUMP must only run if LEVEL_HH is off", "DIVERTER must never be on".

**Options:** `--assume "LEVEL_HH -> LEVEL_HIGH"` (physical relations between inputs; the tank and
conveyor stations add theirs automatically), `--fix NAME=VALUE`, `--domain NAME=v1,v2` (values to try
for numeric inputs; by default each constant the program compares the input with, ±1), `--max-depth`,
`--max-states`, `--time-limit`, `--json`.

Example: [sorter_restart_bug.st](sorter_restart_bug.st) passes `plcwright check` (no lint findings, 7/7
scenarios), but `prove` finds this in 0.02 s:

```text
 VIOLATED no unexpected start of MOTOR
          MOTOR -> SINCE(START_PB, (E_STOP) OR (STOP_PB))
          violated after 3 scan(s); confirmed by timed replay
          scan  1: inputs START_PB, BOX_SENSOR  ->  outputs RUN_LAMP
          scan  2: inputs STOP_PB  ->  outputs -
          scan  3: inputs -  [PAUSETMR (TON) time elapsed]  ->  outputs MOTOR, RUN_LAMP
          timed replay reproduces it at t = 2010 ms
```

## `plcwright chaos`: fault-injection testing

```bash
plcwright chaos my_program.st                      # full fault catalogue on all scenarios
plcwright chaos p.st --fuzz 200 --seed 7           # plus random multi-fault combinations
plcwright chaos p.st --fault stuck:LEVEL_HIGH=0@30s --scenario level_control
```

Each station scenario is re-run with faults injected between the plant/operator and the PLC inputs.
Safety is judged on the **true** signals (what the operator really did, what the plant really
did), not on what the faulty PLC input showed:

| oracle | meaning |
| --- | --- |
| estop | a safe output is ON while E-STOP is really pressed |
| interlock | two interlocked outputs are ON together |
| unexpected_start | a run output started without a real START since the last stop, e-stop or power loss |
| hazard | the plant model reports a hazard (tank overflow, star-delta short circuit) |
| runtime | the program crashed (for example a division by zero on a bad sensor value) |

The default catalogue is built from the program's I/O: wire breaks on E-STOP, STOP and OVERLOAD inputs,
stuck operator buttons, stuck ON/OFF, 20 ms chatter and 300 ms delay on every digital sensor, frozen and
noisy analog values, 50 ms scan jitter, and a 200 ms PLC power blip with a cold restart. Fault specs:

```text
stuck:SIG=1@2s     stuck:SIG=0@2s+1s     break:SIG     chatter:SIG=20ms@1s+1s
delay:SIG=300ms    freeze:SIG@5s         noise:SIG=5   jitter=50ms   blip@3s+200ms
```

ERROR findings are safety violations that the program could prevent. WARNING findings are design issues
that depend on the faulty device itself, for example a normally-open E-STOP input (a broken wire
disables it, so use a normally-closed `E_STOP_OK` contact and a safety relay) or a level-triggered START
(a stuck button restarts the machine, so use `R_TRIG`). The safety score is the share of faulty runs
with no new ERROR, and 0 if the program is unsafe even without faults. Random fuzzing is deterministic
for a given seed, and every unsafe combination is minimised to the smallest set of faults that still
breaks safety.

Example: [tank_no_hh.st](tank_no_hh.st) passes `plcwright check` 6/6, but
`plcwright chaos docs/lab/tank_no_hh.st` reports that the tank overflows when LEVEL_HIGH or LEVEL_LOW
sticks OFF, because the program ignores the independent high-high switch. The built-in `tank_level`
example survives the same faults.

## In the web UI: the Prove and Chaos tabs

`plcwright serve` has the same two features next to **Generate & verify**:

| Prove | Chaos |
| --- | --- |
| ![Prove tab](../images/ui-prove.png) | ![Chaos tab](../images/ui-chaos.png) |

- **Prove** lists every rule with its result (**proved**, **bounded**, **violated**; reachability goals show
  *reachable* / *unreachable*). Pick a violated rule to see the shortest input sequence that breaks it, drawn on a
  timeline (inputs, outputs, timer events, the violating scan highlighted) and listed scan by scan, plus the timed
  replay when there is one. Add your own formal properties, plain-English rules, reachability goals and input
  assumptions under *Add your own rules*.
- **Chaos** shows the faults that were tried (runs, unsafe, warnings, degraded, alarm raised per fault), the
  findings with their fix hints and the safety score. Choose your own faults, a number of random multi-fault runs
  and the seed under *Choose the faults yourself*.
- Both analyse the program in the editor, a built-in example, or one of two bundled samples that pass the normal
  checks but have a real flaw (`sorter_restart_bug`, `tank_no_hh`; the same programs as in this folder).

The tabs call `POST /api/prove` and `POST /api/chaos` (JSON in, the same JSON as `--json` out). They use the same
access token, rate limit and concurrency cap as the other expensive endpoints, and the server caps their work:
at most 60 s and depth 500 for `prove`, 120 s and 200 random runs for `chaos`, 20 entries per list.

```bash
curl -s localhost:8765/api/prove -H 'Content-Type: application/json' \
  -d '{"example": "sorter_restart_bug", "specs": ["MOTOR must never run while E_STOP is pressed"]}'
```

## `plcwright mcp`: PLCwright as a tool for AI agents

```json
{ "mcpServers": { "plcwright": { "command": "plcwright", "args": ["mcp"] } } }
```

The Model Context Protocol server runs over stdio (JSON-RPC 2.0, protocol versions 2024-11-05 to
2025-11-25) and offers these tools:

| tool | what it does |
| --- | --- |
| `check_program` | compile check, safety lint, simulation |
| `prove_program` | model checking with station rules plus custom or English properties |
| `chaos_test` | fault-injection campaign |
| `generate_program` | NL → checked ST with the provider configured in the server environment |
| `list_stations`, `get_example` | discovery |

API keys are read from the server environment (as for the CLI) and are never accepted as tool
arguments, so they cannot leak into an agent transcript.
