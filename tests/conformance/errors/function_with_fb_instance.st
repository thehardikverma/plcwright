(* FUNCTIONs have no memory, so they cannot hold FB instances.
   ERROR ST018 6:7 cannot contain function block instances
*)
FUNCTION Delayed : BOOL
  VAR_INPUT x : BOOL; END_VAR
  VAR t : TON; END_VAR
  t(IN := x, PT := T#1s);
  Delayed := t.Q;
END_FUNCTION
PROGRAM Main
  VAR q : BOOL; END_VAR
  q := Delayed(TRUE);
END_PROGRAM
