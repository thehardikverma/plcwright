(* STEP is an SFC keyword; matiec rejects it as a variable name.
   ERROR ST002 5:7 reserved
*)
PROGRAM Main
  VAR step : INT; END_VAR
  step := 1;
END_PROGRAM
