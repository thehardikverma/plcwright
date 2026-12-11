(* An enumeration value that exists in two types must be qualified.
   ERROR ST019 10:8 write it as Mode#IDLE
*)
TYPE
  Mode : (IDLE, RUNNING);
  Pump : (IDLE, PUMPING);
END_TYPE
PROGRAM Main
  VAR m : Mode; END_VAR
  m := IDLE;
END_PROGRAM
