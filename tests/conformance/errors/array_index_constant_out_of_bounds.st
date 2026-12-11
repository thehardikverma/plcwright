(* A constant array index outside the declared bounds.
   ERROR ST012 6:8 outside the bounds 1..3
*)
PROGRAM Main
  VAR data : ARRAY[1..3] OF INT; END_VAR
  data[4] := 1;
END_PROGRAM
