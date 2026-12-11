(* Recursion is not allowed in IEC 61131-3.
   ERROR ST018 4 calls itself
*)
FUNCTION Fact : DINT
  VAR_INPUT n : DINT; END_VAR
  IF n <= 1 THEN Fact := 1; ELSE Fact := n * Fact(n - 1); END_IF;
END_FUNCTION
PROGRAM Main
  VAR r : DINT; END_VAR
  r := Fact(5);
END_PROGRAM
