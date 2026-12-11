(* matiec only accepts block comments. The program still simulates, but the
   analyzer reports the // comment as an error.
   ERROR ST020 7:3 not supported by matiec
*)
PROGRAM Main
  VAR n : INT; END_VAR
  // count scans
  n := n + 1;
END_PROGRAM
