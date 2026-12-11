(* Conformance: CASE with lists, ranges and ELSE; FOR with BY (also negative);
   WHILE and REPEAT; EXIT and CONTINUE (inner loop only).
   set SELECTOR = 4
   scan
   expect BAND = 2
   expect EVENS = 30
   expect COUNTDOWN = 55
   expect FIRST_BIG = 6
   expect WHILE_N = 64
   expect REPEAT_N = 5
   expect PAIRS = 6
   set SELECTOR = 42
   scan
   expect BAND = 9
   set SELECTOR = 7
   scan
   expect BAND = 3
*)
PROGRAM Main
  VAR_INPUT SELECTOR : INT; END_VAR
  VAR_OUTPUT
    BAND : INT;
    EVENS : INT;
    COUNTDOWN : INT;
    FIRST_BIG : INT;
    WHILE_N : INT;
    REPEAT_N : INT;
    PAIRS : INT;
  END_VAR
  VAR i : INT; j : INT; END_VAR

  CASE SELECTOR OF
    0: BAND := 0;
    1, 2: BAND := 1;
    3..5: BAND := 2;
    6..8, 10: BAND := 3;
  ELSE
    BAND := 9;
  END_CASE;

  EVENS := 0;
  FOR i := 0 TO 10 BY 2 DO
    EVENS := EVENS + i;
  END_FOR;

  COUNTDOWN := 0;
  FOR i := 10 TO 1 BY -1 DO
    COUNTDOWN := COUNTDOWN + i;
  END_FOR;

  FIRST_BIG := -1;
  FOR i := 1 TO 100 DO
    IF i * i > 30 THEN
      FIRST_BIG := i;
      EXIT;
    END_IF;
  END_FOR;

  WHILE_N := 1;
  WHILE WHILE_N < 50 DO
    WHILE_N := WHILE_N * 2;
  END_WHILE;

  REPEAT_N := 0;
  REPEAT
    REPEAT_N := REPEAT_N + 1;
  UNTIL REPEAT_N >= 5
  END_REPEAT;

  PAIRS := 0;
  FOR i := 1 TO 4 DO
    FOR j := 1 TO 4 DO
      IF j <= i THEN
        CONTINUE;
      END_IF;
      PAIRS := PAIRS + 1;
    END_FOR;
  END_FOR;
END_PROGRAM
