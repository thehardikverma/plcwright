(* The FOR variable may not be changed inside the loop.
   ERROR ST014 7:5 must not be assigned inside the loop
*)
PROGRAM Main
  VAR i : INT; END_VAR
  FOR i := 1 TO 10 DO
    i := i + 1;
  END_FOR;
END_PROGRAM
