(* Function block outputs are read-only from outside the block.
   ERROR ST017 12:3 only VAR_INPUT can be written
*)
FUNCTION_BLOCK Valve
  VAR_INPUT open_cmd : BOOL; END_VAR
  VAR_OUTPUT is_open : BOOL; END_VAR
  is_open := open_cmd;
END_FUNCTION_BLOCK
PROGRAM Main
  VAR v : Valve; END_VAR
  v(open_cmd := TRUE);
  v.is_open := FALSE;
END_PROGRAM
