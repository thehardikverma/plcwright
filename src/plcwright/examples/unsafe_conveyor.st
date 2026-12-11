(* DELIBERATELY UNSAFE demo program - shows what the safety checker catches.
   Do not use this on anything real. *)
PROGRAM UnsafeConveyor
VAR_INPUT
    START_PB   : BOOL;
    STOP_PB    : BOOL;
    E_STOP     : BOOL;
    BOX_SENSOR : BOOL;
END_VAR
VAR_OUTPUT
    MOTOR    : BOOL := TRUE;    (* energised at power-up! *)
    RUN_LAMP : BOOL;
END_VAR
VAR
    PauseTimer : TON;
    Unused     : TON;
END_VAR

IF START_PB THEN
    MOTOR := TRUE;               (* latched with no way to stop *)
END_IF;

IF BOX_SENSOR THEN
    PauseTimer(IN := TRUE, PT := T#2s);   (* timer only called inside IF: never resets *)
    MOTOR := FALSE;
END_IF;

IF PauseTimer.Q THEN
    MOTOR := TRUE;
END_IF;

RUN_LAMP := MOTOR;
END_PROGRAM
