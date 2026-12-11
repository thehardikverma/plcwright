(* Sorting conveyor with a subtle bug: after a jam pause the belt restarts
   through a timer even if the operator pressed STOP during the pause.
   Every normal scenario passes; `plcwright prove` finds the input sequence. *)
PROGRAM SorterRestartBug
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
    Paused  := FALSE;
    Running := TRUE;     (* BUG: resumes even if STOP was pressed during the pause *)
END_IF;

MOTOR    := Running AND NOT Paused AND NOT E_STOP AND NOT STOP_PB;
RUN_LAMP := Running;
END_PROGRAM
