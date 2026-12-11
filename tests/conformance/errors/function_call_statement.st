(* A FUNCTION called as a statement (matiec only accepts function calls in expressions).
   ERROR ST013 11:3 use its result in an expression
*)
FUNCTION Twice : INT
  VAR_INPUT x : INT; END_VAR
  Twice := x * 2;
END_FUNCTION
PROGRAM Main
  VAR n : INT; END_VAR
  n := Twice(3);
  Twice(4);
END_PROGRAM
