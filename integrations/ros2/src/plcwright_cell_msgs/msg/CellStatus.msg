# Plant-side state of the pick-and-place cell.
builtin_interfaces/Time stamp
float64 plant_time
string robot_state        # DISABLED, HOMING, READY, RUNNING, DONE
string robot_step         # current motion step, e.g. "approach pick"
string motion_backend     # kinematic, ros2_control, moveit
bool holding
uint32 parts_on_belt
uint32[] bin_a
uint32[] bin_b
uint32 missed_picks
uint32 zone_violations
float64[] tip_xyz
string scenario
bool scenario_done
bool scenario_passed
