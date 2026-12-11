(* IF conditions must be BOOL.
   ERROR ST006 6:6 must be BOOL
*)
PROGRAM Main
  VAR n : INT; END_VAR
  IF n THEN
    n := 0;
  END_IF;
END_PROGRAM
