(* FOR loop variables must be integers.
   ERROR ST014 6:3 must be an integer type
*)
PROGRAM Main
  VAR r : REAL; n : INT; END_VAR
  FOR r := 1 TO 3 DO
    n := n + 1;
  END_FOR;
END_PROGRAM
