(* Classic start/stop motor latch with emergency stop. *)
PROGRAM MotorStartStop
VAR_INPUT
    START_PB : BOOL;
    STOP_PB  : BOOL;
    E_STOP   : BOOL;
END_VAR
VAR_OUTPUT
    MOTOR      : BOOL;
    RUN_LAMP   : BOOL;
    FAULT_LAMP : BOOL;
END_VAR

(* Seal-in latch: START sets, STOP/E_STOP break the circuit (stop dominant) *)
MOTOR      := (START_PB OR MOTOR) AND NOT STOP_PB AND NOT E_STOP;
RUN_LAMP   := MOTOR;
FAULT_LAMP := E_STOP;
END_PROGRAM
