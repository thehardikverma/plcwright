(* The sorter from sorter_restart_bug.st with the restart bug fixed: the end of the
   pause only clears Paused, so a STOP pressed during the pause is respected.
   `plcwright diff-prove docs/lab/sorter_restart_bug.st docs/lab/sorter_fixed.st`
   shows the shortest input sequence where the fix changes behaviour. *)
PROGRAM SorterFixed
VAR_INPUT
    START_PB   : BOOL;
    STOP_PB    : BOOL;
    E_STOP     : BOOL;
    BOX_SENSOR : BOOL;
END_VAR
VAR_OUTPUT
    MOTOR    : BOOL;
    RUN_LAMP : BOOL;
END_VAR
VAR
    Running  : BOOL;
    Paused   : BOOL;
    PauseTmr : TON;
    BoxEdge  : R_TRIG;
END_VAR

BoxEdge(CLK := BOX_SENSOR);
IF E_STOP THEN
    Running := FALSE;
    Paused  := FALSE;    (* E-STOP clears everything, as it should *)
ELSIF STOP_PB THEN
    Running := FALSE;
ELSIF START_PB THEN
    Running := TRUE;
END_IF;

(* pause 2 s for every new box *)
IF BoxEdge.Q AND Running THEN
    Paused := TRUE;
END_IF;
PauseTmr(IN := Paused, PT := T#2s);
IF PauseTmr.Q THEN
    Paused  := FALSE;    (* FIX: Running keeps its value, so STOP during the pause wins *)
END_IF;

MOTOR    := Running AND NOT Paused AND NOT E_STOP AND NOT STOP_PB;
RUN_LAMP := Running;
END_PROGRAM
