(* Bit shifts need a bit-string operand.
   ERROR ST008 6:8 expects a bit string
*)
PROGRAM Main
  VAR n : INT; END_VAR
  n := SHL(n, 2);
END_PROGRAM
