(* Conformance: ARRAY - 1-D, 2-D, non-zero lower bounds, initialisers with repeat
   counts, arrays of STRUCT, index expressions.
   scan
   expect TOTAL = 15
   expect GRID[2,3] = 6
   expect GRID[3,1] = 3
   expect CORNER = 9
   expect FILLED = [7, 7, 7, 1, 2]
   expect NEG[-1] = 10
   expect RECIPES[2].SPEED = 40.0
   expect RECIPES[1].NAME_ID = 1
   expect BEST = 2
*)
TYPE
  Recipe : STRUCT
    name_id : INT;
    speed : REAL;
  END_STRUCT;
END_TYPE

PROGRAM Main
  VAR_OUTPUT TOTAL : INT; CORNER : INT; BEST : INT; END_VAR
  VAR
    data : ARRAY[1..5] OF INT := [1, 2, 3, 4, 5];
    grid : ARRAY[1..3, 1..3] OF INT;
    filled : ARRAY[0..4] OF INT := [3(7), 1, 2];
    neg : ARRAY[-2..2] OF INT;
    recipes : ARRAY[1..3] OF Recipe;
    i : INT;
    j : INT;
  END_VAR
  TOTAL := 0;
  FOR i := 1 TO 5 DO
    TOTAL := TOTAL + data[i];
  END_FOR;
  FOR i := 1 TO 3 DO
    FOR j := 1 TO 3 DO
      grid[i, j] := i * j;
    END_FOR;
  END_FOR;
  CORNER := grid[3, 3];
  neg[-1] := 10;
  FOR i := 1 TO 3 DO
    recipes[i].name_id := i;
    recipes[i].speed := INT_TO_REAL(i) * 20.0;
  END_FOR;
  BEST := 1;
  FOR i := 2 TO 3 DO
    IF recipes[i].speed > recipes[BEST].speed AND recipes[i].speed < 50.0 THEN
      BEST := i;
    END_IF;
  END_FOR;
END_PROGRAM
