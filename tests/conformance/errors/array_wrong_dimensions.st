(* A 2-D array indexed with one subscript.
   ERROR ST012 6:3 2 dimension(s) but 1 index
*)
PROGRAM Main
  VAR grid : ARRAY[1..3, 1..3] OF INT; END_VAR
  grid[1] := 1;
END_PROGRAM
