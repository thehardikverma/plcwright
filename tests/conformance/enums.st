(* Conformance: enumerations - default value, qualified literals, CASE on an enum,
   equality tests and state machines.
   scan
   expect STATE = IDLE
   set START = TRUE
   scan
   expect STATE = RUNNING
   expect MOTOR = TRUE
   set START = FALSE
   set JAM = TRUE
   scan
   expect STATE = FAULT
   expect MOTOR = FALSE
   expect ALARM = TRUE
   expect IS_FAULT = TRUE
*)
TYPE
  MachineState : (IDLE, RUNNING, FAULT);
  Color : (RED, GREEN, BLUE) := GREEN;
END_TYPE

PROGRAM Main
  VAR_INPUT START : BOOL; JAM : BOOL; END_VAR
  VAR_OUTPUT MOTOR : BOOL; ALARM : BOOL; IS_FAULT : BOOL; END_VAR
  VAR state : MachineState; lamp : Color; END_VAR
  CASE state OF
    IDLE:
      IF START THEN state := RUNNING; END_IF;
    RUNNING:
      IF JAM THEN state := MachineState#FAULT; END_IF;
    FAULT:
      lamp := RED;
  END_CASE;
  IF state = FAULT THEN lamp := Color#RED; END_IF;
  MOTOR := state = RUNNING;
  ALARM := lamp = RED;
  IS_FAULT := state <> IDLE AND state <> RUNNING;
END_PROGRAM
