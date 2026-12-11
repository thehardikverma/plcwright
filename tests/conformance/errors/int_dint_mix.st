(* matiec does not widen INT to DINT implicitly.
   ERROR ST008 6:12 convert with INT_TO_DINT()
*)
PROGRAM Main
  VAR count : INT; total : DINT; END_VAR
  total := count;
END_PROGRAM
