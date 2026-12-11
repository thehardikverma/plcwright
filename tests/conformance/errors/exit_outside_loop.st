(* EXIT outside a loop. matiec passes it through as a C `break;` outside any loop, so the generated C does not build.
   matiec-accepts
   ERROR ST015 8:3 only allowed inside FOR/WHILE/REPEAT
*)
PROGRAM Main
  VAR n : INT; END_VAR
  n := 1;
  EXIT;
END_PROGRAM
