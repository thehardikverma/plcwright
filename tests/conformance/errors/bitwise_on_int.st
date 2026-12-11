(* Bitwise AND on INT: matiec only allows it on BOOL and bit strings.
   ERROR ST008 6:18 use BYTE/WORD/DWORD
*)
PROGRAM Main
  VAR flags : INT; END_VAR
  flags := flags AND 16#0F;
END_PROGRAM
