(* Too many positional arguments for a FUNCTION.
   ERROR ST013 10:8 takes at most 1 input
*)
FUNCTION Twice : INT
  VAR_INPUT x : INT; END_VAR
  Twice := x * 2;
END_FUNCTION
PROGRAM Main
  VAR n : INT; END_VAR
  n := Twice(3, 4);
END_PROGRAM
