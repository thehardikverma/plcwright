(* matiec needs a decimal point in REAL literals, also with an exponent or a type prefix.
   ERROR ST020 7:12 write 1.0E3
   ERROR ST020 8:12 write REAL#2.0
*)
PROGRAM Main
  VAR r : REAL; END_VAR
  r := r + 1E3;
  r := r * REAL#2;
END_PROGRAM
