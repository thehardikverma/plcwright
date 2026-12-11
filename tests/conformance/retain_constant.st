(* Conformance: VAR CONSTANT, VAR RETAIN and warm/cold restart.
   scan 3
   expect RUNS = 3
   expect SCANS = 3
   expect LIMIT_HIT = FALSE
   warm_restart
   scan
   expect RUNS = 4
   expect SCANS = 1
   cold_restart
   scan
   expect RUNS = 1
*)
PROGRAM Main
  VAR_OUTPUT RUNS : DINT; SCANS : DINT; LIMIT_HIT : BOOL; END_VAR
  VAR CONSTANT
    MAX_RUNS : DINT := 1000;
    STEP_SIZE : DINT := 1;
  END_VAR
  VAR RETAIN
    run_counter : DINT;
  END_VAR
  VAR scan_counter : DINT; END_VAR
  run_counter := run_counter + STEP_SIZE;
  scan_counter := scan_counter + STEP_SIZE;
  RUNS := run_counter;
  SCANS := scan_counter;
  LIMIT_HIT := run_counter >= MAX_RUNS;
END_PROGRAM
