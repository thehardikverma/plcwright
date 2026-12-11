(* IF without END_IF.
   SYNTAX 8:1 missing ELSE / ELSIF / END_IF
*)
PROGRAM Main
  VAR n : INT; END_VAR
  IF n > 0 THEN
    n := 0;
END_PROGRAM
