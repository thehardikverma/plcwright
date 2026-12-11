(* Conformance: standard function blocks - TON, TOF, TP, CTU, CTD, CTUD, R_TRIG,
   F_TRIG, SR and RS - driven through simulated time (`advance` moves the clock).
   set X = TRUE
   scan
   expect TON_Q = FALSE
   expect TP_Q = TRUE
   expect TOF_Q = TRUE
   expect RISE = TRUE
   expect UP_CV = 1
   expect SR_Q = TRUE
   expect RS_Q = FALSE
   advance 300
   expect TON_Q = TRUE
   expect TON_ET = 250
   expect TP_Q = FALSE
   expect RISE = FALSE
   expect UP_CV = 1
   set X = FALSE
   scan
   expect TON_Q = FALSE
   expect TOF_Q = TRUE
   expect FALL = TRUE
   expect SR_Q = TRUE
   expect RS_Q = FALSE
   advance 600
   expect TOF_Q = FALSE
   set X = TRUE
   scan
   set X = FALSE
   scan
   set X = TRUE
   scan
   expect UP_CV = 3
   expect UP_Q = TRUE
   expect DOWN_CV = 3
   expect UPDOWN_CV = 3
*)
PROGRAM Main
  VAR_INPUT X : BOOL; END_VAR
  VAR_OUTPUT
    TON_Q : BOOL; TON_ET : TIME; TOF_Q : BOOL; TP_Q : BOOL;
    RISE : BOOL; FALL : BOOL;
    UP_CV : INT; UP_Q : BOOL; DOWN_CV : INT; UPDOWN_CV : INT;
    SR_Q : BOOL; RS_Q : BOOL;
  END_VAR
  VAR
    on_delay : TON; off_delay : TOF; pulse : TP;
    r1 : R_TRIG; f1 : F_TRIG;
    up : CTU; down : CTD; updown : CTUD;
    set_dom : SR; reset_dom : RS;
    started : BOOL;
  END_VAR
  on_delay(IN := X, PT := T#250ms, Q => TON_Q, ET => TON_ET);
  off_delay(IN := X, PT := T#500ms, Q => TOF_Q);
  pulse(IN := X, PT := T#200ms, Q => TP_Q);
  r1(CLK := X, Q => RISE);
  f1(CLK := X, Q => FALL);
  up(CU := X, R := FALSE, PV := 3, Q => UP_Q, CV => UP_CV);
  down(CD := X, LD := NOT started, PV := 5, CV => DOWN_CV);
  updown(CU := X, CD := FALSE, R := FALSE, LD := FALSE, PV := 10, CV => UPDOWN_CV);
  set_dom(S1 := TRUE, R := TRUE, Q1 => SR_Q);
  reset_dom(S := TRUE, R1 := TRUE, Q1 => RS_Q);
  started := TRUE;
END_PROGRAM
