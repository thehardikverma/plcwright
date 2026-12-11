(* Integer literal outside the target type's range.
   ERROR ST008 6:12 does not fit in INT
*)
PROGRAM Main
  VAR count : INT; END_VAR
  count := 70000;
END_PROGRAM
