(* Conformance: STRUCT types - nesting, field defaults, struct initialisers and
   copy-on-assign semantics.
   scan
   expect P1.X = 1.5
   expect P2.X = 1.5
   expect P2.Y = 9.0
   expect P1.Y = 2.0
   expect LINE.B.X = 3.0
   expect AX.HOMED = TRUE
   expect AX.MAX_RPM = 250
   expect AX.POS.Y = 0.0
*)
TYPE
  Point : STRUCT
    x : REAL;
    y : REAL := 2.0;
  END_STRUCT;
  Segment : STRUCT
    a : Point;
    b : Point;
  END_STRUCT;
  Axis : STRUCT
    pos : Point;
    homed : BOOL;
    max_rpm : INT := 100;
  END_STRUCT;
END_TYPE

PROGRAM Main
  VAR
    p1 : Point;
    p2 : Point;
    line : Segment;
    ax : Axis := (homed := TRUE, max_rpm := 250);
  END_VAR
  p1.x := 1.5;
  p2 := p1;          (* copies the value *)
  p2.y := 9.0;       (* p1 is not affected *)
  line.b.x := 3.0;
  ax.pos.y := 0.0;
END_PROGRAM
