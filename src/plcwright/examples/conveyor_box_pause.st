(* Conveyor with start/stop, emergency stop and a 2 s pause at the box sensor.
   I/O names follow the conveyor station contract: plcwright stations --io conveyor *)
PROGRAM ConveyorBoxPause
VAR_INPUT
    START_PB   : BOOL;   (* TRUE while START is pressed *)
    STOP_PB    : BOOL;   (* TRUE while STOP is pressed *)
    E_STOP     : BOOL;   (* TRUE while the emergency stop is active *)
    BOX_SENSOR : BOOL;   (* TRUE while a box is in front of the photo-eye *)
END_VAR
VAR_OUTPUT
    MOTOR      : BOOL;   (* conveyor motor contactor *)
    RUN_LAMP   : BOOL;
    FAULT_LAMP : BOOL;
END_VAR
VAR
    Running    : BOOL;          (* operator run request (latched) *)
    Pausing    : BOOL;          (* TRUE during the 2 s box pause *)
    BoxEdge    : R_TRIG;        (* detects a NEW box arriving *)
    PauseTimer : TON;
END_VAR

(* 1. Run latch: STOP and E_STOP always win over START *)
IF E_STOP OR STOP_PB THEN
    Running := FALSE;
ELSIF START_PB THEN
    Running := TRUE;
END_IF;

(* 2. A new box arriving starts a 2 s pause *)
BoxEdge(CLK := BOX_SENSOR);
IF BoxEdge.Q AND Running THEN
    Pausing := TRUE;
END_IF;
PauseTimer(IN := Pausing, PT := T#2s);
IF PauseTimer.Q OR NOT Running THEN
    Pausing := FALSE;
END_IF;

(* 3. Outputs: one assignment each *)
MOTOR      := Running AND NOT Pausing AND NOT E_STOP;
RUN_LAMP   := Running AND NOT E_STOP;
FAULT_LAMP := E_STOP;
END_PROGRAM
