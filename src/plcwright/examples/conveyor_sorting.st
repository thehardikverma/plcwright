(* Sorting conveyor: tall boxes are pushed off by the diverter. *)
PROGRAM ConveyorSorting
VAR_INPUT
    START_PB    : BOOL;
    STOP_PB     : BOOL;
    E_STOP      : BOOL;
    BOX_SENSOR  : BOOL;   (* box present at the measuring point *)
    TALL_SENSOR : BOOL;   (* TRUE when the box at the measuring point is tall *)
END_VAR
VAR_OUTPUT
    MOTOR      : BOOL;
    DIVERTER   : BOOL;   (* TRUE = gate open, box goes to the reject lane *)
    RUN_LAMP   : BOOL;
    FAULT_LAMP : BOOL;
END_VAR
VAR
    Running     : BOOL;
    TallSeen    : BOOL;
    BoxGone     : F_TRIG;   (* falling edge of BOX_SENSOR: box has left the sensor *)
    DivertDelay : TON;      (* travel time from sensor to diverter *)
    DivertHold  : TP;       (* how long the gate stays open *)
END_VAR

IF E_STOP OR STOP_PB THEN
    Running := FALSE;
ELSIF START_PB THEN
    Running := TRUE;
END_IF;

(* Remember a tall box while it is in front of the sensor *)
IF BOX_SENSOR AND TALL_SENSOR THEN
    TallSeen := TRUE;
END_IF;

(* When the tall box leaves the sensor, wait for it to reach the gate *)
BoxGone(CLK := BOX_SENSOR);
DivertDelay(IN := TallSeen AND NOT BOX_SENSOR AND Running, PT := T#600ms);
DivertHold(IN := DivertDelay.Q, PT := T#1s);
IF DivertDelay.Q OR NOT Running THEN
    TallSeen := FALSE;
END_IF;

MOTOR      := Running AND NOT E_STOP;
DIVERTER   := DivertHold.Q AND Running AND NOT E_STOP;
RUN_LAMP   := Running AND NOT E_STOP;
FAULT_LAMP := E_STOP;
END_PROGRAM
