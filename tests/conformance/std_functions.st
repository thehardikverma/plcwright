(* Conformance: standard numeric, selection, bit-string and conversion functions
   with matiec semantics (REAL_TO_INT rounds to nearest with ties to even,
   unsigned targets clamp negatives to 0, integer conversions wrap, TIME
   conversions count seconds).
   scan
   expect ABS_V = 5
   expect SQRT_V = 3.0
   expect MIN_V = 2
   expect MAX_V = 9
   expect LIMIT_V = 10
   expect SEL_V = 20
   expect MUX_V = 30
   expect MOD_V = 2
   expect EXPT_V = 8.0
   expect TRUNC_V = 2
   expect ROUND_TIE = 2
   expect ROUND_TIE_ODD = 4
   expect ROUND_NEG = -2
   expect ROUND_NEAR = 3
   expect CLAMP_U = 0
   expect WRAP = -1
   expect TO_REAL = 7.0
   expect FROM_BOOL = 1
   expect SECS = 2
   expect AS_TIME = 3000
   expect SHL_V = 16#00F0
   expect SHR_V = 16#000F
   expect ROL_V = 16#01
   expect ROR_V = 16#80
   expect MASKED = 16#0F
   expect XORED = 16#FF
   expect INVERTED = 16#F0
   expect WORD_INT = 255
   expect TRIG = 1.0
   expect LOG_V = 2.0
*)
PROGRAM Main
  VAR_OUTPUT
    ABS_V : INT; SQRT_V : REAL; MIN_V : INT; MAX_V : INT; LIMIT_V : INT;
    SEL_V : INT; MUX_V : INT; MOD_V : INT; EXPT_V : REAL; TRUNC_V : INT;
    ROUND_TIE : INT; ROUND_TIE_ODD : INT; ROUND_NEG : INT; ROUND_NEAR : INT; CLAMP_U : UINT; WRAP : INT; TO_REAL : REAL; FROM_BOOL : INT;
    SECS : DINT; AS_TIME : TIME;
    SHL_V : WORD; SHR_V : WORD; ROL_V : BYTE; ROR_V : BYTE;
    MASKED : BYTE; XORED : BYTE; INVERTED : BYTE; WORD_INT : INT;
    TRIG : REAL; LOG_V : REAL;
  END_VAR
  VAR b : BYTE := 16#F0; w : WORD := 16#0F; d : DINT := 65535; END_VAR
  ABS_V := ABS(-5);
  SQRT_V := SQRT(9.0);
  MIN_V := MIN(7, 2, 5);
  MAX_V := MAX(3, 9);
  LIMIT_V := LIMIT(0, 42, 10);
  SEL_V := SEL(TRUE, 10, 20);
  MUX_V := MUX(2, 10, 20, 30);
  MOD_V := 17 MOD 5;
  EXPT_V := EXPT(2.0, 3);
  TRUNC_V := TRUNC(2.9);
  ROUND_TIE := REAL_TO_INT(2.5);
  ROUND_TIE_ODD := REAL_TO_INT(3.5);
  ROUND_NEG := REAL_TO_INT(-2.5);
  ROUND_NEAR := REAL_TO_INT(2.6);
  CLAMP_U := REAL_TO_UINT(-3.0);
  WRAP := DINT_TO_INT(d);
  TO_REAL := INT_TO_REAL(7);
  FROM_BOOL := BOOL_TO_INT(TRUE);
  SECS := TIME_TO_DINT(T#2s500ms);
  AS_TIME := DINT_TO_TIME(3);
  SHL_V := SHL(w, 4);
  SHR_V := SHR(WORD#16#F0, 4);
  ROL_V := ROL(BYTE#16#80, 1);
  ROR_V := ROR(BYTE#16#01, 1);
  MASKED := b AND BYTE#16#3F;
  MASKED := MASKED OR BYTE#16#0F;
  MASKED := MASKED AND BYTE#16#0F;
  XORED := b XOR BYTE#16#0F;
  INVERTED := NOT BYTE#16#0F;
  WORD_INT := WORD_TO_INT(WORD#16#FF);
  TRIG := SIN(0.0) + COS(0.0);
  LOG_V := LOG(100.0);
END_PROGRAM
