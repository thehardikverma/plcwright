(* Writing a field the STRUCT does not have.
   ERROR ST005 9:3 has no field
*)
TYPE
  Point : STRUCT x : REAL; y : REAL; END_STRUCT;
END_TYPE
PROGRAM Main
  VAR p : Point; END_VAR
  p.z := 1.0;
END_PROGRAM
