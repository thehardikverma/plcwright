(* matiec's library declares typed overloads (ADD_INT, XOR_BOOL, CTU_DINT...),
   so those names cannot be used for variables either.
   ERROR ST002 6:7 standard function
*)
PROGRAM Main
  VAR add_int : INT; END_VAR
  add_int := 1;
END_PROGRAM
