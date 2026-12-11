(* An integer CASE label on an enumeration selector can never match. matiec accepts it, so this is a warning.
   WARNING ST019 11 never runs
*)
TYPE
  Mode : (IDLE, RUNNING);
END_TYPE
PROGRAM Main
  VAR m : Mode; n : INT; END_VAR
  CASE m OF
    IDLE: n := 1;
    5: n := 2;
  END_CASE;
END_PROGRAM
