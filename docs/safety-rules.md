# Safety rules

The linter combines **static rules** (looking at the code) with **dynamic
probes** (running the program in the interpreter with randomised and scripted
inputs). Every finding has a rule id, a severity, line numbers and a fix hint.

> These checks help you catch common mistakes early. They are **not** a
> certified safety assessment. Real machines need hardwired, safety-rated
> emergency-stop circuits (EN ISO 13850, EN ISO 13849-1, IEC 62061) and a
> review by a qualified engineer.

| Rule | Severity | What it catches | How |
| --- | --- | --- | --- |
| SAF001 | ERROR | No emergency-stop input, or it is declared but never used | static |
| SAF002 | ERROR | An actuator can stay ON while E-STOP is active (checked in the same scan and while held) | probe |
| SAF003 | WARNING / INFO | Output written in several places outside one IF/CASE (double coil). Safe `:= FALSE` overrides guarded by E-STOP/STOP/fault are allowed | static |
| SAF004 | ERROR | Something is set `TRUE` but never reset | static |
| SAF005 | ERROR | Seal-in (`X := A OR X`) without an `AND NOT <stop>` term, or the STOP input is never used | static |
| SAF006 | ERROR / WARNING / INFO | Timer/FB read but never called, called inside IF/CASE (freezes), `IN := TRUE`, called twice per scan, zero preset, unused | static |
| SAF007 | ERROR | Output initialised `TRUE`, or energised at power-up without any command | static + probe |
| SAF008 | WARNING | START wins when START and STOP are pressed together | probe |
| SAF009 | ERROR | Program writes to a physical input | static |
| SAF010 | ERROR | Interlocked outputs (e.g. star/delta contactors, conflicting traffic lights) ON together | probe |
| SAF011 | WARNING | WHILE/REPEAT loops (scan-time / watchdog risk) | static |
| SAF012 | INFO | Input declared but never used | static |
| SAF013 | WARNING / INFO | I/O names outside the station contract (the simulator cannot drive them) | static |
| SAF014 | ERROR | Runtime error (division by zero, runaway loop) found while probing | probe |
| SAF015 | ERROR | Machine restarts by itself when E-STOP is released | probe |

## Conventions the rules assume

- `E_STOP = TRUE` means the emergency stop is active. Inverted (normally
  closed) names such as `E_STOP_OK`, `ESTOP_NC` or `SAFETY_OK` are recognised
  and handled automatically.
- Station metadata defines which outputs are actuators (`safe_outputs`), which
  must be OFF at power-up, and which pairs are interlocked.
- For the traffic station the `FAULT` input plays the e-stop role: it must
  force the safe state (no green lamps).

## Adding a rule

Add a method to `Linter` in `src/plcwright/safety/linter.py`, register the id
in `RULES`, document it here, and add tests with one program that triggers it
and one that does not.
