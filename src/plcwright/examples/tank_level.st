(* Tank level control with hysteresis and an independent high-high trip. *)
PROGRAM TankLevel
VAR_INPUT
    START_PB   : BOOL;
    STOP_PB    : BOOL;
    E_STOP     : BOOL;
    RESET_PB   : BOOL;
    LEVEL_LOW  : BOOL;   (* level >= 20 % *)
    LEVEL_HIGH : BOOL;   (* level >= 80 % *)
    LEVEL_HH   : BOOL;   (* level >= 95 %, independent safety switch *)
END_VAR
VAR_OUTPUT
    PUMP     : BOOL;
    RUN_LAMP : BOOL;
    ALARM    : BOOL;
END_VAR
VAR
    AutoMode : BOOL;     (* operator has started automatic control *)
    Filling  : BOOL;     (* hysteresis state *)
    HHLatch  : BOOL;     (* high-high trip, needs RESET once the level is back down *)
END_VAR

IF E_STOP OR STOP_PB THEN
    AutoMode := FALSE;
ELSIF START_PB THEN
    AutoMode := TRUE;
END_IF;

(* Hysteresis: start below LOW (or on START if below HIGH), stop at HIGH *)
IF NOT AutoMode OR LEVEL_HIGH THEN
    Filling := FALSE;
ELSIF NOT LEVEL_LOW OR START_PB THEN
    Filling := TRUE;
END_IF;

(* High-high trip latches until reset with the level below HH *)
IF LEVEL_HH THEN
    HHLatch := TRUE;
ELSIF RESET_PB THEN
    HHLatch := FALSE;
END_IF;

PUMP     := Filling AND NOT HHLatch AND NOT LEVEL_HH AND NOT E_STOP;
RUN_LAMP := AutoMode AND NOT E_STOP;
ALARM    := HHLatch;
END_PROGRAM
