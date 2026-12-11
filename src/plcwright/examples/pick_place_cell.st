(* Pick-and-place cell: infeed conveyor + robot arm, grey parts to bin A, red parts to bin B.
   The PLC sequences the cell and talks to the robot controller through a handshake. *)
PROGRAM PickPlaceCell
VAR_INPUT
    START_PB     : BOOL;
    STOP_PB      : BOOL;
    E_STOP       : BOOL;
    RESET_PB     : BOOL;
    PART_AT_PICK : BOOL;   (* part at the conveyor end stop *)
    PART_RED     : BOOL;   (* colour sensor at the pick position *)
    ROBOT_READY  : BOOL;
    ROBOT_BUSY   : BOOL;
    ROBOT_DONE   : BOOL;
    ROBOT_CLEAR  : BOOL;   (* arm outside the conveyor zone *)
    PART_GRIPPED : BOOL;
END_VAR
VAR_OUTPUT
    CONVEYOR     : BOOL;
    ROBOT_ENABLE : BOOL;
    ROBOT_START  : BOOL;
    ROBOT_JOB    : INT;    (* 1 = bin A, 2 = bin B *)
    RUN_LAMP     : BOOL;
    FAULT_LAMP   : BOOL;
    PART_COUNT   : INT;
END_VAR
VAR
    Running : BOOL;
    State   : INT;         (* 0 idle, 10 job requested, 20 waiting for DONE to drop *)
    Job     : INT := 1;    (* kept through an E-STOP so a held part goes to the right bin *)
END_VAR

(* Mode: STOP ends the cycle (the robot may finish its job), E-STOP aborts everything *)
IF E_STOP OR STOP_PB THEN
    Running := FALSE;
ELSIF START_PB THEN
    Running := TRUE;
END_IF;
IF E_STOP THEN
    State := 0;
END_IF;
IF RESET_PB AND NOT Running THEN
    PART_COUNT := 0;
END_IF;

CASE State OF
    0:  (* idle: start a job for a waiting part, or to place a part still held after an E-STOP *)
        IF Running AND ROBOT_READY AND (PART_AT_PICK OR PART_GRIPPED) THEN
            IF PART_AT_PICK AND NOT PART_GRIPPED THEN
                IF PART_RED THEN Job := 2; ELSE Job := 1; END_IF;
            END_IF;
            State := 10;
        END_IF;
    10: (* job requested: hold START until the robot reports DONE *)
        IF ROBOT_DONE THEN
            PART_COUNT := PART_COUNT + 1;
            State := 20;
        END_IF;
    20: (* handshake: START is dropped, wait for DONE to clear *)
        IF NOT ROBOT_DONE THEN
            State := 0;
        END_IF;
END_CASE;

ROBOT_JOB    := Job;
ROBOT_START  := State = 10 AND NOT E_STOP;
ROBOT_ENABLE := (Running OR State <> 0) AND NOT E_STOP;
CONVEYOR     := Running AND NOT E_STOP AND NOT PART_AT_PICK AND ROBOT_CLEAR;
RUN_LAMP     := Running AND NOT E_STOP;
FAULT_LAMP   := E_STOP;
END_PROGRAM
