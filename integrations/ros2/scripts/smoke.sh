#!/usr/bin/env bash
# Headless end-to-end run of the cell: launch, play a scenario, check the result.
#   scripts/smoke.sh <result_dir> [launch args...]
#   scripts/smoke.sh /tmp/cell sim:=gazebo motion:=moveit scenario:=pick_cycle
# Needs a sourced ROS 2 Jazzy + this workspace (source install/setup.bash).
set -uo pipefail
out=${1:?usage: smoke.sh RESULT_DIR [launch args]}
shift
mkdir -p "$out"
rm -f "$out/result.json"
backend=
for a in "$@"; do
  case $a in
    sim:=none) backend=kinematic ;;
    motion:=moveit) backend=moveit ;;
  esac
done
backend=${backend:-ros2_control}
has_scenario=0
for a in "$@"; do [[ $a == scenario:=* ]] && has_scenario=1; done
args=("$@")
[[ $has_scenario == 1 ]] || args+=(scenario:=pick_cycle)
echo "== ros2 launch plcwright_cell cell.launch.py ${args[*]} exit_on_done:=true result_dir:=$out"
timeout --signal=INT "${SMOKE_TIMEOUT:-420}" \
  ros2 launch plcwright_cell cell.launch.py "${args[@]}" exit_on_done:=true result_dir:="$out" \
  > "$out/launch.log" 2>&1
echo "== launch exited with $?"
grep -E "plcwright_cell\]|plcwright_plc\]" "$out/launch.log" | grep -vE "LOCALHOST|localhost_only" | tail -n 25
ros2 run plcwright_cell check_result "$out" --expect-backend "$backend"
