(* Conformance: user FUNCTIONs - inputs, locals, named arguments, nesting, RETURN, VAR_IN_OUT.
   set A = 7
   scan
   expect SQ = 49
   expect HYP = 5.0
   expect CLAMPED = 100
   expect NEG_CLAMPED = 0
   expect NESTED = 98
   expect SIGNED = -1
   expect ACC = 10
   expect AVG = 2.5
*)
TYPE
  Samples : ARRAY[1..4] OF REAL;
END_TYPE

FUNCTION Square : DINT
  VAR_INPUT x : DINT; END_VAR
  Square := x * x;
END_FUNCTION

FUNCTION Hypot : REAL
  VAR_INPUT a : REAL; b : REAL; END_VAR
  VAR s : REAL; END_VAR
  s := a * a + b * b;
  Hypot := SQRT(s);
END_FUNCTION

FUNCTION Clamp : INT
  VAR_INPUT v : INT; lo : INT; hi : INT; END_VAR
  Clamp := v;
  IF v < lo THEN
    Clamp := lo;
    RETURN;
  END_IF;
  IF v > hi THEN
    Clamp := hi;
  END_IF;
END_FUNCTION

FUNCTION Sign : INT
  VAR_INPUT v : DINT; END_VAR
  IF v > 0 THEN Sign := 1; ELSIF v < 0 THEN Sign := -1; ELSE Sign := 0; END_IF;
END_FUNCTION

FUNCTION AddTo : BOOL
  VAR_IN_OUT total : INT; END_VAR
  VAR_INPUT amount : INT; END_VAR
  total := total + amount;
  AddTo := TRUE;
END_FUNCTION

FUNCTION Mean : REAL
  VAR_IN_OUT values : Samples; END_VAR  (* array inputs must be VAR_IN_OUT for matiec *)
  VAR i : INT; sum : REAL; END_VAR
  FOR i := 1 TO 4 DO
    sum := sum + values[i];
  END_FOR;
  Mean := sum / 4.0;
END_FUNCTION

PROGRAM Main
  VAR_INPUT A : DINT; END_VAR
  VAR_OUTPUT
    SQ : DINT;
    HYP : REAL;
    CLAMPED : INT;
    NEG_CLAMPED : INT;
    NESTED : DINT;
    SIGNED : INT;
    ACC : INT := 3;
    AVG : REAL;
  END_VAR
  VAR ok : BOOL; readings : Samples := [1.0, 2.0, 3.0, 4.0]; END_VAR
  SQ := Square(A);
  HYP := Hypot(b := 4.0, a := 3.0);
  CLAMPED := Clamp(v := 250, lo := 0, hi := 100);
  NEG_CLAMPED := Clamp(-5, 0, 100);
  NESTED := Square(A) + Square(A);
  SIGNED := Sign(-A);
  ok := AddTo(total := ACC, amount := 7);
  AVG := Mean(values := readings);
END_PROGRAM
