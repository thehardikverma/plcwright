(* Reading a variable that was never declared.
   ERROR ST001 6:8 is not declared
*)
PROGRAM Main
  VAR n : INT; END_VAR
  n := missing + 1;
END_PROGRAM
