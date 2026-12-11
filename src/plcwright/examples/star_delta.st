(* Star-delta starter: 5 s in star, 100 ms dead-time, then delta. *)
PROGRAM StarDelta
VAR_INPUT
    START_PB : BOOL;
    STOP_PB  : BOOL;
    E_STOP   : BOOL;
    OVERLOAD : BOOL;   (* thermal overload relay tripped *)
END_VAR
VAR_OUTPUT
    MAIN_K     : BOOL;
    STAR_K     : BOOL;
    DELTA_K    : BOOL;
    RUN_LAMP   : BOOL;
    FAULT_LAMP : BOOL;
END_VAR
VAR
    Running   : BOOL;
    StarTimer : TON;   (* time in star *)
    DeadTimer : TON;   (* gap between star off and delta on *)
END_VAR

IF E_STOP OR STOP_PB OR OVERLOAD THEN
    Running := FALSE;
ELSIF START_PB THEN
    Running := TRUE;
END_IF;

StarTimer(IN := Running, PT := T#5s);
DeadTimer(IN := StarTimer.Q, PT := T#100ms);

MAIN_K     := Running AND NOT E_STOP AND NOT OVERLOAD;
STAR_K     := MAIN_K AND NOT StarTimer.Q AND NOT DELTA_K;
DELTA_K    := MAIN_K AND DeadTimer.Q AND NOT STAR_K;
RUN_LAMP   := MAIN_K;
FAULT_LAMP := E_STOP OR OVERLOAD;
END_PROGRAM
