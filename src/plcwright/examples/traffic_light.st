(* Push-button pedestrian crossing (pelican crossing).
   State: 0 car green, 1 car yellow, 2 all red, 3 walk, 4 all red, 9 fault flash *)
PROGRAM PedestrianCrossing
VAR_INPUT
    PED_BUTTON : BOOL;
    FAULT      : BOOL;
END_VAR
VAR_OUTPUT
    CAR_RED    : BOOL;
    CAR_YELLOW : BOOL;
    CAR_GREEN  : BOOL;
    PED_RED    : BOOL;
    PED_GREEN  : BOOL;
END_VAR
VAR
    State     : INT := 0;
    Request   : BOOL;
    StepTimer : TON;     (* time spent in the current state *)
    Preset    : TIME := T#5s;
    FlashTmr  : TON;
    Flash     : BOOL;
    LastState : INT := -1;
END_VAR

IF PED_BUTTON THEN
    Request := TRUE;
END_IF;

IF FAULT THEN
    State := 9;
END_IF;

(* restart the step timer whenever the state changes *)
StepTimer(IN := (State = LastState), PT := Preset);
LastState := State;

CASE State OF
    0: Preset := T#5s;                       (* minimum car green *)
       IF StepTimer.Q AND Request THEN State := 1; END_IF;
    1: Preset := T#3s;                       (* car yellow *)
       IF StepTimer.Q THEN State := 2; END_IF;
    2: Preset := T#1500ms;                   (* all red clearance *)
       IF StepTimer.Q THEN State := 3; Request := FALSE; END_IF;
    3: Preset := T#7s;                       (* pedestrians walk *)
       IF StepTimer.Q THEN State := 4; END_IF;
    4: Preset := T#2s;                       (* all red clearance *)
       IF StepTimer.Q THEN State := 0; END_IF;
    9: Preset := T#1s;
       IF NOT FAULT THEN State := 2; END_IF;  (* leave fault via all-red *)
ELSE
    State := 9;
END_CASE;

(* 500 ms flasher for fault mode *)
FlashTmr(IN := NOT FlashTmr.Q, PT := T#500ms);
IF FlashTmr.Q THEN
    Flash := NOT Flash;
END_IF;

CAR_GREEN  := State = 0;
CAR_YELLOW := (State = 1) OR (State = 9 AND Flash);
CAR_RED    := State = 2 OR State = 3 OR State = 4;
PED_GREEN  := State = 3;
PED_RED    := NOT PED_GREEN AND State <> 9;
END_PROGRAM
