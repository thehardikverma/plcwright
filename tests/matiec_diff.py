"""Differential testing: run a program both in the PLCwright simulator and as
real matiec-generated C, scan by scan, and compare every variable.

matiec translates ST to C; this module adds a tiny harness (init, set inputs,
advance __CURRENT_TIME, call the program body, print variables), builds it with
the system C compiler and replays the same script in the interpreter. Any
difference in integer wrapping, rounding, TIME arithmetic, timers, counters,
string functions, enums, arrays or structs shows up as a mismatch.
"""

from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from plcwright.compiler.matiec import _lib_dir, find_iec2c
from plcwright.st import parse
from plcwright.st.interpreter import Interpreter
from plcwright.st.model import get_model
from plcwright.st.types import FBT, ArrayT, EnumT, EnumValue, StructT, SubrangeT, Type

_SHIM = """
#include <math.h>
#include <stdlib.h>
#include <stdarg.h>
#include <stdio.h>
int iec_lib_snprintf(char *s, size_t n, const char *f, ...) {
  va_list a; va_start(a, f); int r = vsnprintf(s, n, f, a); va_end(a); return r;
}
double iec_lib_strtod(const char *n, char **e) { return strtod(n, e); }
float iec_lib_strtof(const char *n, char **e) { return strtof(n, e); }
double iec_lib_acos(double x) { return acos(x); }
double iec_lib_asin(double x) { return asin(x); }
double iec_lib_atan(double x) { return atan(x); }
double iec_lib_cos(double x) { return cos(x); }
double iec_lib_exp(double x) { return exp(x); }
double iec_lib_fmod(double x, double y) { return fmod(x, y); }
double iec_lib_log(double x) { return log(x); }
double iec_lib_log10(double x) { return log10(x); }
double iec_lib_pow(double x, double y) { return pow(x, y); }
double iec_lib_sin(double x) { return sin(x); }
double iec_lib_sqrt(double x) { return sqrt(x); }
double iec_lib_tan(double x) { return tan(x); }
"""

STOP = {"warm_restart", "cold_restart", "runtime_error"}  # not modelled by the bare C harness


def available() -> bool:
    return find_iec2c() is not None and shutil.which("gcc") is not None


def _leaves(t: Type, c_expr: str, path: str, get: Callable):
    """Yield (label, category, C expression, python getter) for every scalar inside a variable."""
    if isinstance(t, FBT):
        return
    if isinstance(t, ArrayT):
        sizes = [hi - lo + 1 for lo, hi in t.dims]
        for k in range(t.size):
            idx, rest = [], k
            for n in reversed(sizes):
                idx.append(rest % n)
                rest //= n
            cell = f"{c_expr}.table" + "".join(f"[{i}]" for i in reversed(idx))
            # arrays of elementary types hold __IEC_<T>_t cells; arrays of structs hold the struct itself
            cell = cell if isinstance(t.elem, StructT) else cell + ".value"
            yield from _leaves(t.elem, cell, f"{path}#{k}", lambda g=get, k=k: g().data[k])
        return
    if isinstance(t, StructT):
        for f, ft in t.fields.items():
            # elementary fields are __IEC_<T>_t wrappers; struct/array fields are stored directly
            cell = f"{c_expr}.{f}" + ("" if isinstance(ft, (StructT, ArrayT)) else ".value")
            yield from _leaves(ft, cell, f"{path}.{f}", lambda g=get, f=f: g().values[f])
        return
    cat = t.base.category if isinstance(t, SubrangeT) else t.category
    yield path, cat, c_expr, get


def _c_print(label: str, cat: str, x: str) -> str:
    if cat in ("REAL",):
        return f'printf("{label}=%.9g\\n", (double)({x}));'
    if cat in ("TIME", "DATE", "TOD", "DT"):
        return f'printf("{label}=%lld\\n", (long long)({x}).tv_sec * 1000 + ({x}).tv_nsec / 1000000);'
    if cat == "STRING":
        return f'printf("{label}=%.*s\\n", (int)({x}).len, (char *)({x}).body);'
    return f'printf("{label}=%lld\\n", (long long)({x}));'


def _py_value(cat: str, v):
    if isinstance(v, EnumValue):
        return v.ordinal
    if cat == "BOOL":
        return int(bool(v))
    if cat == "REAL":
        return float(v)
    return v


def _c_literal(v) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    return repr(v)


def random_script(src: str, scans: int = 60, seed: int = 1) -> list[str]:
    """A seeded script that toggles BOOL inputs, varies REAL inputs and advances time irregularly."""
    import random

    prog = parse(src)
    bools = [d.name for d in prog.decls if d.section == "VAR_INPUT" and d.type_name == "BOOL"]
    reals = [d.name for d in prog.decls if d.section == "VAR_INPUT" and d.type_name == "REAL"]
    rng = random.Random(seed)
    script = []
    for _ in range(scans):
        for n in bools:
            if rng.random() < 0.15:
                script.append(f"set {n} = {'TRUE' if rng.random() < 0.5 else 'FALSE'}")
        for n in reals:
            if rng.random() < 0.2:
                script.append(f"set {n} = {rng.uniform(0, 100):.3f}")
        script.append(f"advance {rng.choice([10, 50, 100, 250, 700])}")
    return script


def compare(src: str, script: list[str], value: Callable, workdir: str | None = None) -> list[str]:
    """Run `script` (conformance commands) on ST source `src` in both worlds; return the mismatches."""
    prog = parse(src)
    model = get_model(prog)
    interp = Interpreter(prog)
    pname = prog.name
    leaves = []
    for d in prog.decls:
        t = model.vars[pname][d.name]
        if isinstance(t, EnumT):
            leaves.append((d.name, "ENUM", f"data__.{d.name}.value", lambda n=d.name: interp.get(n)))
            continue
        leaves.extend(_leaves(t, f"data__.{d.name}.value", d.name, lambda n=d.name: interp.get(n)))

    body: list[str] = []
    expected: list[list[tuple[str, str, object]]] = []
    now = 0

    def step():
        interp.scan(now)
        body.append(f"__CURRENT_TIME.tv_sec = {now // 1000}; __CURRENT_TIME.tv_nsec = {(now % 1000) * 1000000};")
        body.append(f"{pname}_body__(&data__);")
        body.append('printf("--\\n");')
        snap = []
        for label, cat, cx, get in leaves:
            body.append(_c_print(label, cat, cx))
            snap.append((label, cat, _py_value(cat, get())))
        expected.append(snap)

    for ln in script:
        cmd, _, rest = ln.partition(" ")
        if cmd in STOP:
            break
        if cmd == "set":
            name, _, val = rest.partition("=")
            v = value(val)
            interp.set(name.strip(), v)
            body.append(f"data__.{name.strip().upper()}.value = {_c_literal(v)};")
        elif cmd == "scan":
            for _ in range(int(rest or 1)):
                step()
        elif cmd == "advance":
            now += int(rest)
            step()

    harness = (
        '#include <stdio.h>\n#include "iec_std_lib.h"\n#include "accessor.h"\n'
        "TIME __CURRENT_TIME;\nBOOL __DEBUG;\n"
        f'#include "POUS.h"\n#include "POUS.c"\n{_SHIM}\n'
        f"int main(void) {{\n  static {pname}_data__ data__;  /* zeroed: stack garbage in the flags would mark variables as forced */\n  {pname}_init__(&data__, 0);\n  "
        + "\n  ".join(body)
        + "\n  return 0;\n}\n"
    )
    iec2c = find_iec2c()
    assert iec2c is not None
    lib = _lib_dir(iec2c)
    assert lib is not None, "matiec lib/ directory not found"
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = workdir or tmp_dir
        st = Path(tmp) / "prog.st"
        st.write_text(src)
        r = subprocess.run([str(iec2c), "-I", str(lib), "-T", tmp, str(st)], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
        (Path(tmp) / "harness.c").write_text(harness)
        exe = Path(tmp) / "harness"
        r = subprocess.run(
            ["gcc", "-w", "-I", tmp, "-I", str(lib / "C"), str(Path(tmp) / "harness.c"), "-o", str(exe), "-lm"],
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, r.stderr[-3000:]
        out = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30).stdout
    scans = [blk.strip().splitlines() for blk in out.split("--\n")[1:]]
    problems = []
    for i, (lines, snap) in enumerate(zip(scans, expected, strict=True)):
        for line, (label, cat, want) in zip(lines, snap, strict=True):
            got_s = line.partition("=")[2]
            if cat == "REAL":
                ok = math.isclose(float(got_s), float(want), rel_tol=1e-6, abs_tol=1e-6)
            elif cat == "STRING":
                ok = got_s == want
            else:
                ok = int(got_s) == int(want)
            if not ok:
                problems.append(f"scan {i + 1}: {label}: matiec C = {got_s!r}, simulator = {want!r}")
    return problems
