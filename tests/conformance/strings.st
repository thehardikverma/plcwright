(* Conformance: STRING variables, $-escapes and the standard string functions.
   scan
   expect GREETING = 'Hello, PLC'
   expect N = 10
   expect L = 'Hel'
   expect R = 'PLC'
   expect M = 'llo'
   expect POS = 8
   expect INS = 'Hello, my PLC'
   expect DEL = 'Hello PLC'
   expect REP = 'Hello, ST'
   expect QUOTED = 'it$'s'
   expect NUM_TEXT = '42'
   expect PARSED = 123
   expect SAME = TRUE
*)
PROGRAM Main
  VAR_OUTPUT
    GREETING : STRING; N : INT; L : STRING; R : STRING; M : STRING; POS : INT;
    INS : STRING; DEL : STRING; REP : STRING; QUOTED : STRING; NUM_TEXT : STRING;
    PARSED : INT; SAME : BOOL;
  END_VAR
  GREETING := CONCAT('Hello, ', 'PLC');
  N := LEN(GREETING);
  L := LEFT(GREETING, 3);
  R := RIGHT(GREETING, 3);
  M := MID(GREETING, 3, 3);
  POS := FIND(GREETING, 'PLC');
  INS := INSERT(GREETING, 'my ', 7);
  DEL := DELETE(GREETING, 1, 6);
  REP := REPLACE(GREETING, 'ST', 3, 8);
  QUOTED := 'it$'s';
  NUM_TEXT := INT_TO_STRING(42);
  PARSED := STRING_TO_INT('123');
  SAME := GREETING = 'Hello, PLC';
END_PROGRAM
