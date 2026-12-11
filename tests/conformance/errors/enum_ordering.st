(* Enumeration values only support = and <>.
   ERROR ST008 9:12 only be compared with = and <>
*)
TYPE
  Level : (LOW, MEDIUM, HIGH);
END_TYPE
PROGRAM Main
  VAR l : Level; hot : BOOL; END_VAR
  hot := l > LOW;
END_PROGRAM
