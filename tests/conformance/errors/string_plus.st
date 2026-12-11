(* Strings are joined with CONCAT, not +.
   ERROR ST008 6:10 use CONCAT()
*)
PROGRAM Main
  VAR a : STRING; b : STRING; END_VAR
  a := a + b;
END_PROGRAM
