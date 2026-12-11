# Lab features: prove, diff-prove, why, chaos, regress, mcp

Optional commands that go beyond "it compiles and the scenarios pass". All of them are pure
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

**Timed properties:** `HELD(x, ms)` is TRUE once `x` has been TRUE for at least `ms` milliseconds;
`RESPONDS(trigger, response, ms[, abort])` fails when `response` is not TRUE within `ms` of a rising edge
of `trigger` (an optional `abort` condition cancels the obligation). Durations are integer literals or
`T#` literals. Timed properties switch the checker to **exact timing**: the real timers run with a fixed
scan time (`--scan-ms`, default 10 ms), so presets matter and results are exact for that scan time.
`--exact` forces exact timing for untimed properties too.

**Plain-English specs (offline):** for example "A and B must never be on together", "when E_STOP is
pressed, MOTOR must be off", "MOTOR must never run while E_STOP is pressed", "MOTOR may only run after
START_PB since the last STOP_PB", "PUMP must only run if LEVEL_HH is off", "DIVERTER must never be on".
Timed sentences (durations in ms, s, seconds or min):

| sentence | property |
| --- | --- |
| after START_PB, MOTOR is on within 100 ms | `RESPONDS(START_PB, MOTOR, 100)` |
| … within 100 ms unless E_STOP or STOP_PB is pressed | `RESPONDS((START_PB) AND NOT (E_STOP OR STOP_PB), MOTOR, 100, E_STOP OR STOP_PB)` |
| when E_STOP is pressed, MOTOR must be off within 20 ms | `RESPONDS(E_STOP, NOT MOTOR, 20)` |
| if LEVEL_HIGH for 2 s then ALARM | `HELD(LEVEL_HIGH, 2000) -> ALARM` |
| if LEVEL_HIGH is on for 2 s, ALARM must be on within 500 ms | `RESPONDS(HELD(LEVEL_HIGH, 2000), ALARM, 500)` |
| PUMP must never be on for more than 30 s | `NOT HELD(PUMP, 30001)` |

```text
$ plcwright prove star_delta --station none --scan-ms 100 \
    --spec "after START_PB, DELTA_K is on within 4 s unless E_STOP or STOP_PB or OVERLOAD"
 VIOLATED after START_PB, DELTA_K is on within 4 s unless E_STOP or STOP_PB or OVERLOAD
          violated after 42 scan(s) (4200 ms with a 100 ms scan)
          scan   1: t=   100 ms inputs START_PB  ->  outputs MAIN_K, STAR_K, RUN_LAMP
          scans 2-42 (41x): t=200..4200 ms inputs -  ->  outputs MAIN_K, STAR_K, RUN_LAMP
```

With "within 6 s" the same spec is PROVED (the star phase lasts 5 s).

**Options:** `--assume "LEVEL_HH -> LEVEL_HIGH"` (physical relations between inputs; the tank and
conveyor stations add theirs automatically), `--fix NAME=VALUE`, `--domain NAME=v1,v2` (values to try
for numeric inputs; by default each constant the program compares the input with, ±1), `--state
NAME=VALUE` (start with an internal variable set, e.g. a latch read from the PLC's online view),
`--exact`, `--scan-ms`, `--max-depth` (default 500 scans, more for long timed specs), `--max-states`,
`--time-limit`, `--json`, `--save-scenario DIR` (see `regress` below).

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

## `plcwright diff-prove`: prove that a change changed only what you meant

```bash
plcwright diff-prove old.st new.st                    # alias: plcwright equiv
plcwright diff-prove old.st new.st --ignore RUN_LAMP  # this output may change
plcwright diff-prove old.st new.st --allow "E_STOP"   # outputs may differ while E_STOP is pressed
plcwright diff-prove old.st new.st --exact --scan-ms 50
```

Both programs run side by side on the **same** inputs (the product machine) and every output they share
is compared after every scan, over every reachable pair of states. The result is either **EQUIVALENT**
(a proof) or, per differing output, the **shortest** input sequence that makes them disagree, with both
programs' outputs at every scan and the time on real timers. `--allow` takes any condition over the
shared inputs and `OLD.X` / `NEW.X` internal variables. Outputs that exist in only one program are
listed, not compared.

Timing: by default timers are abstract (any preset) and same-named timers in the two programs elapse
together, so "equivalent" means equivalent for any preset. When a shared timer's preset changed, the
check switches to exact timing automatically with the coarsest scan time that divides the presets (10 to
100 ms); `--abstract` keeps the preset-free comparison.

Example: [sorter_fixed.st](sorter_fixed.st) fixes the restart bug of
[sorter_restart_bug.st](sorter_restart_bug.st). diff-prove shows that the fix changes behaviour exactly
in the buggy case, and nowhere else:

```text
$ plcwright diff-prove docs/lab/sorter_restart_bug.st docs/lab/sorter_fixed.st
 DIFFERS  RUN_LAMP: old = True, new = False after 2 scan(s) (real timers: t = 2010 ms)
          scan   1: inputs START_PB, BOX_SENSOR  ->  outputs OLD.RUN_LAMP, NEW.RUN_LAMP
          scan   2: inputs STOP_PB  [PAUSETMR (TON) time elapsed]  ->  outputs OLD.RUN_LAMP
 DIFFERS  MOTOR: old = True, new = False after 3 scan(s) (real timers: t = 2010 ms)
          scan   1: inputs START_PB, BOX_SENSOR  ->  outputs OLD.RUN_LAMP, NEW.RUN_LAMP
          scan   2: inputs STOP_PB  ->  outputs -
          scan   3: inputs -  [PAUSETMR (TON) time elapsed]  ->  outputs OLD.MOTOR, OLD.RUN_LAMP
```

With `--allow "OLD.RUNNING <> NEW.RUNNING" --allow "OLD.PAUSED <> NEW.PAUSED"` the two are proved
equivalent: they differ only after their latches disagree. Changing the pause from `T#2s` to `T#3s`
gives `timer PAUSETMR preset changed (T#2000ms -> T#3000ms): comparing with exact timing` and
`MOTOR: old = True, new = False after 21 scan(s) at t = 2100 ms`.

## `plcwright why`: why won't it run?

```bash
plcwright why tank_level PUMP                               # alias: plcwright why-not
plcwright why tank_level PUMP --state HHLATCH=1 --fix RESET_PB=0
plcwright why p.st "DIVERTER AND NOT MOTOR"                  # any condition
```

Searches every reachable state for one where the target is TRUE, starting from power-up or from the
`--state` you give (internal variables, e.g. online values), with `--fix` inputs held (a stuck sensor, a
button nobody presses). The answer is the **shortest** input sequence and the time it takes on real
timers, or a **proof** that the target can never turn on, with the conditions that block it:

```text
$ plcwright why tank_level PUMP --state HHLATCH=1 --fix RESET_PB=0
PUMP can NEVER turn ON (proved over all 4 reachable states)

blocked by (conditions on the way to it that never change):
  line  43: HHLATCH is always TRUE  (in the logic of PUMP)
  line  39: RESET_PB is never TRUE  (in the logic of HHLATCH)
```

Blockers are the conditions on the assignments and FB calls that feed the target (followed through up
to five variables) that were never TRUE or never FALSE in any reachable state. If every condition can
change but never all together, `why` says the parts of the target exclude each other.

## `--save-scenario` and `plcwright regress`: findings become permanent tests

```bash
plcwright prove docs/lab/sorter_restart_bug.st --save-scenario regressions/
plcwright why p.st MOTOR --save-scenario regressions/
plcwright diff-prove old.st new.st --save-scenario regressions/
plcwright chaos tank_level --save-scenario regressions/
plcwright regress p.st regressions/          # PASS/FAIL per file, exit code 1 on any failure
```

Every violated property, `why` witness, `diff-prove` difference and chaos finding is written as a JSON
file (`"format": "plcwright-regression/1"`) that `regress` replays on the real timed interpreter:

| saved from | the scenario checks |
| --- | --- |
| `prove` | the violated property holds at every scan of the counterexample's input schedule |
| `why` | the target becomes TRUE within the same time |
| `diff-prove` | the NEW program's outputs along the differing input sequence (pins the reviewed behaviour) |
| `chaos` | the same station scenario and faults no longer cause the saved violation or any new ERROR |

```text
$ plcwright regress docs/lab/sorter_restart_bug.st regressions/
 FAIL  sorterrestartbug_no_unexpected_start_of_motor.json  [inputs] 'MOTOR -> SINCE(START_PB, (E_STOP) OR (STOP_PB))' broken at t = 2010 ms
$ plcwright regress docs/lab/sorter_fixed.st regressions/
 PASS  sorterrestartbug_no_unexpected_start_of_motor.json  [inputs] 1 property(ies) held
```

Input schedules list only the scans where an input changes, so the files stay small and reviewable.
Scenarios that depend on a timer outcome the real presets never produced are not saved.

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

## `plcwright mcp`: PLCwright as a tool for AI agents

```json
{ "mcpServers": { "plcwright": { "command": "plcwright", "args": ["mcp"] } } }
```

The Model Context Protocol server runs over stdio (JSON-RPC 2.0, protocol versions 2024-11-05 to
2025-11-25) and offers these tools:

| tool | what it does |
| --- | --- |
| `check_program` | compile check, safety lint, simulation |
| `prove_program` | model checking with station rules plus custom, timed or English properties |
| `diff_programs` | equivalence check of two versions, shortest differing input sequence |
| `why_not` | shortest way to turn an output on, or proof that nothing can, with blockers |
| `chaos_test` | fault-injection campaign |
| `generate_program` | NL → checked ST with the provider configured in the server environment |
| `list_stations`, `get_example` | discovery |

API keys are read from the server environment (as for the CLI) and are never accepted as tool
arguments, so they cannot leak into an agent transcript.
