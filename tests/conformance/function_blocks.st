(* Conformance: user FUNCTION_BLOCKs - instance state across scans, inputs/outputs,
   `=>` bindings, nested instances, timers inside FBs, VAR_IN_OUT and VAR_TEMP.
   set GO = TRUE
   scan
   expect C1.COUNT = 1
   expect COUNT_OUT = 1
   expect C2.COUNT = 0
   expect DELAYED = FALSE
   advance 600
   expect COUNT_OUT = 2
   expect DELAYED = TRUE
   expect SHARED = 3
   set GO = FALSE
   scan
   expect C1.COUNT = 2
   expect DELAYED = FALSE
   expect EDGES = 1
   set GO = TRUE
   scan
   expect EDGES = 2
*)
FUNCTION_BLOCK Counter
  VAR_INPUT enable : BOOL; END_VAR
  VAR_OUTPUT count : INT; END_VAR
  VAR_TEMP scratch : INT; END_VAR
  scratch := scratch + 1;  (* VAR_TEMP restarts at 0 on every call *)
  IF enable THEN count := count + scratch; END_IF;
END_FUNCTION_BLOCK

FUNCTION_BLOCK Delay
  VAR_INPUT in : BOOL; END_VAR
  VAR_OUTPUT done : BOOL; END_VAR
  VAR_IN_OUT hits : INT; END_VAR
  VAR t : TON; END_VAR
  t(IN := in, PT := T#500ms);
  done := t.Q;
  hits := hits + 1;
END_FUNCTION_BLOCK

FUNCTION_BLOCK EdgeCounter
  VAR_INPUT sig : BOOL; END_VAR
  VAR_OUTPUT edges : INT; END_VAR
  VAR trig : R_TRIG; inner : Counter; END_VAR
  trig(CLK := sig);
  inner(enable := trig.Q);
  edges := inner.count;
END_FUNCTION_BLOCK

PROGRAM Main
  VAR_INPUT GO : BOOL; END_VAR
  VAR_OUTPUT COUNT_OUT : INT; DELAYED : BOOL; EDGES : INT; END_VAR
  VAR
    c1 : Counter;
    c2 : Counter;
    d : Delay;
    e : EdgeCounter;
    shared : INT := 1;
  END_VAR
  c1(enable := GO, count => COUNT_OUT);
  c2(enable := FALSE);
  d(in := GO, hits := shared, done => DELAYED);
  e(sig := GO);
  EDGES := e.edges;
END_PROGRAM
