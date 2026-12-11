(* Arrays of function blocks are not supported by matiec.
   SYNTAX 6:12 arrays of function blocks
*)
PROGRAM Main
  VAR timers : ARRAY[1..2] OF TON; END_VAR
  timers[1](IN := TRUE, PT := T#1s);
END_PROGRAM
