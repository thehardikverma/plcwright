"""Check a cell run: ``ros2 run plcwright_cell check_result RESULT_DIR [--expect-backend moveit]``.

Exit code 0 when the scenario passed. Prints the checks and the run summary (used by CI)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("result_dir")
    ap.add_argument("--expect-backend")
    ap.add_argument("--min-rtf", type=float, default=0.0)
    a = ap.parse_args(argv)
    f = Path(a.result_dir) / "result.json"
    if not f.is_file():
        print(f"no result at {f}: the cell did not finish its scenario", file=sys.stderr)
        return 2
    r = json.loads(f.read_text())
    print(f"{'PASS' if r['passed'] else 'FAIL'} {r['title']}  {json.dumps(r['run'])}")
    for c in r["checks"]:
        print(f"  {'ok  ' if c['passed'] else 'FAIL'} {c['name']} - {c['detail']}")
    ok = bool(r["passed"])
    if a.expect_backend and r["run"]["motion_backend"] != a.expect_backend:
        print(f"expected motion backend {a.expect_backend}, got {r['run']['motion_backend']}", file=sys.stderr)
        ok = False
    rtf = r["run"].get("real_time_factor") or 0
    if rtf < a.min_rtf:
        print(f"real-time factor {rtf} is below {a.min_rtf}", file=sys.stderr)
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
