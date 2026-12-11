(* ST names are case-insensitive: a variable cannot share its name with a type.
   ERROR ST002 8:7 same name as the type
*)
TYPE
  Mode : (MANUAL, AUTO);
END_TYPE
PROGRAM Main
  VAR mode : Mode; END_VAR
  mode := AUTO;
END_PROGRAM
