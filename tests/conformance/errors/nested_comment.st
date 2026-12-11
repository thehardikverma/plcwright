(* matiec does not allow nested comments.
   SYNTAX 6:20 nested comment
*)
PROGRAM Main
  VAR n : INT; END_VAR
  (* outer comment (* inner *) still outer *)
  n := n + 1;
END_PROGRAM
