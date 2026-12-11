(* A missing semicolon is reported where the next statement starts.
   SYNTAX 7:3 expected ';'
*)
PROGRAM Main
  VAR n : INT; END_VAR
  n := 1
  n := 2;
END_PROGRAM
