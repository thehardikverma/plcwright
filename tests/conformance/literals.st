(* Conformance: numeric literal forms - based, underscores, typed and exponent.
   scan
   expect HEX = 255
   expect BIN = 10
   expect OCT = 15
   expect BIG = 1000000
   expect TYPED = 5
   expect SCI = 1500.0
   expect SMALL = 0.025
   expect FLAG = TRUE
   expect BITS = 16#BEEF
*)
PROGRAM Main
  VAR_OUTPUT
    HEX : INT; BIN : INT; OCT : INT; BIG : DINT; TYPED : INT;
    SCI : REAL; SMALL : REAL; FLAG : BOOL; BITS : WORD;
  END_VAR
  HEX := 16#FF;
  BIN := 2#1010;
  OCT := 8#17;
  BIG := 1_000_000;
  TYPED := INT#5;
  SCI := 1.5E3;
  SMALL := 2.5e-2;
  FLAG := BOOL#1;
  BITS := WORD#16#BEEF;
END_PROGRAM
