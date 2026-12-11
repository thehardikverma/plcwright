(* Conformance: subrange types and aliases with initial values.
   scan
   expect PCT = 51
   expect LEVEL = 3
   expect SPEED_SET = 1500
   runtime_error PERCENT
*)
TYPE
  Percent : INT (0..100) := 50;
  Speed : DINT := 1500;
END_TYPE

PROGRAM Main
  VAR_OUTPUT PCT : Percent; LEVEL : SINT (1..5) := 3; SPEED_SET : Speed; END_VAR
  VAR n : INT; END_VAR
  n := n + 1;
  PCT := PCT + 1;
  IF n > 1 THEN
    PCT := PCT * 4;  (* 204 is out of range: a runtime error in the simulator *)
  END_IF;
END_PROGRAM
