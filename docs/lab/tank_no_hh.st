(* Typical first-draft tank program: fills between LOW and HIGH but ignores the
   independent high-high switch. Passes the normal tests, fails chaos testing. *)
PROGRAM TankNoHH
VAR_INPUT
    START_PB   : BOOL;
    STOP_PB    : BOOL;
    E_STOP     : BOOL;
    LEVEL_LOW  : BOOL;
    LEVEL_HIGH : BOOL;
END_VAR
VAR_OUTPUT
    PUMP     : BOOL;
    RUN_LAMP : BOOL;
END_VAR
VAR
    Auto    : BOOL;
    Filling : BOOL;
END_VAR

IF E_STOP OR STOP_PB THEN
    Auto := FALSE;
ELSIF START_PB THEN
    Auto := TRUE;
END_IF;

IF NOT LEVEL_LOW THEN
    Filling := TRUE;
ELSIF LEVEL_HIGH THEN
    Filling := FALSE;
END_IF;

PUMP     := Auto AND Filling AND NOT E_STOP;
RUN_LAMP := Auto;
END_PROGRAM
