(* An ARRAY passed by value into a FUNCTION. matiec accepts the ST but the C it
   generates does not compile, so the analyzer rejects it and suggests VAR_IN_OUT.
   matiec-accepts
   ERROR ST018 10:13 declare it in VAR_IN_OUT
*)
TYPE
  Samples : ARRAY[1..3] OF REAL;
END_TYPE
FUNCTION First : REAL
  VAR_INPUT values : Samples; END_VAR
  First := values[1];
END_FUNCTION
PROGRAM Main
  VAR readings : Samples; r : REAL; END_VAR
  r := First(readings);
END_PROGRAM
