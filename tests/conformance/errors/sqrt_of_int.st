(* SQRT needs a REAL argument.
   ERROR ST008 6:8 expects a REAL argument
*)
PROGRAM Main
  VAR r : REAL; END_VAR
  r := SQRT(2);
END_PROGRAM
