(* Batch counter: run until 5 boxes have passed, then stop and light the lamp.
   RESET_PB clears the count. *)
PROGRAM BatchCounter
VAR_INPUT
    START_PB   : BOOL;
    STOP_PB    : BOOL;
    E_STOP     : BOOL;
    RESET_PB   : BOOL;
    BOX_SENSOR : BOOL;
END_VAR
VAR_OUTPUT
    MOTOR      : BOOL;
    RUN_LAMP   : BOOL;   (* steady = running *)
    FAULT_LAMP : BOOL;
    BATCH_DONE : BOOL;
    BOX_COUNT  : INT;
END_VAR
VAR
    Running : BOOL;
    Counter : CTU;
END_VAR

Counter(CU := BOX_SENSOR, R := RESET_PB, PV := 5);
BOX_COUNT  := Counter.CV;
BATCH_DONE := Counter.Q;

IF E_STOP OR STOP_PB OR Counter.Q THEN
    Running := FALSE;
ELSIF START_PB THEN
    Running := TRUE;
END_IF;

MOTOR      := Running AND NOT E_STOP;
RUN_LAMP   := Running AND NOT E_STOP;
FAULT_LAMP := E_STOP;
END_PROGRAM
