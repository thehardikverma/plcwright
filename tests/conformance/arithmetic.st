(* Conformance: integer arithmetic edge cases, checked against matiec's C:
   division truncates toward zero, MOD takes the sign of the dividend,
   assignments wrap to the target width, unsigned types wrap at zero.
   scan
   expect DIV_NEG = -3
   expect MOD_NEG = -1
   expect MOD_POS = 1
   expect OVERFLOW = -32768
   expect UNDERFLOW = 255
   expect DINT_WRAP = -2147483648
   expect REAL_DIV = 3.5
   expect PRECEDENCE = 14
   expect POWER = 1024.0
   expect NEG_POWER = 0.25
   expect UNARY = 5
   expect CMP_CHAIN = TRUE
   expect BOOL_XOR = TRUE
*)
PROGRAM Main
  VAR_OUTPUT
    DIV_NEG : INT; MOD_NEG : INT; MOD_POS : INT; OVERFLOW : INT; UNDERFLOW : USINT;
    DINT_WRAP : DINT; REAL_DIV : REAL; PRECEDENCE : INT; POWER : REAL; NEG_POWER : REAL;
    UNARY : INT; CMP_CHAIN : BOOL; BOOL_XOR : BOOL;
  END_VAR
  VAR big : INT := 32767; small : USINT; d : DINT := 2147483647; a : INT := 7; END_VAR
  DIV_NEG := -a / 2;
  MOD_NEG := -a MOD 2;
  MOD_POS := a MOD -2;
  OVERFLOW := big + 1;
  UNDERFLOW := small - 1;
  DINT_WRAP := d + 1;
  REAL_DIV := 7.0 / 2.0;
  PRECEDENCE := 2 + 3 * 4;
  POWER := 2.0 ** 10;
  NEG_POWER := 2.0 ** -2;
  UNARY := -(-5);
  CMP_CHAIN := (a > 2) AND (a <= 7) OR FALSE;
  BOOL_XOR := TRUE XOR FALSE;
END_PROGRAM
