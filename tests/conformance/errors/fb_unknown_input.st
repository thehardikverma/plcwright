(* A standard FB called with a parameter it does not have.
   ERROR ST005 6:39 TON has no input PRESET
*)
PROGRAM Main
  VAR t : TON; END_VAR
  t(IN := TRUE, PT := T#1s, PRESET := T#2s);
END_PROGRAM
