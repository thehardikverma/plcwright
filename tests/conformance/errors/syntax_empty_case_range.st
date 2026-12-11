(* A CASE range with the bounds reversed.
   SYNTAX 7:5 empty CASE range
*)
PROGRAM Main
  VAR n : INT; END_VAR
  CASE n OF
    5..1: n := 0;
  END_CASE;
END_PROGRAM
