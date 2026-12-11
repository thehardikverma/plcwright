"""Wrapper around matiec's `iec2c` compiler.

matiec is located via (in order): the MATIEC_PATH env var (path to iec2c or to
its folder), `tools/matiec/iec2c` in a source checkout, then `iec2c` on PATH.
If it cannot be found, the built-in parser + analyzer is used instead and the
result says so (backend = "builtin")."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..st import STSyntaxError, analyze, parse

_ERR_RE = re.compile(
    r"^(?P<file>[^:\n]+):(?P<l1>\d+)(?:-(?P<c1>\d+)\.\.(?P<l2>\d+)-(?P<c2>\d+))?:\s*(?P<kind>error|warning)\s*:?\s*(?P<msg>.*)$",
    re.I | re.M,
)


@dataclass
class CompileMessage:
    line: int
    column: int
    severity: str  # error | warning
    message: str
    source: str  # matiec | builtin


@dataclass
class CompileResult:
    ok: bool
    backend: str  # matiec | builtin
    messages: list = field(default_factory=list)
    backend_note: str = ""
    raw_output: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def find_iec2c() -> Path | None:
    env = os.environ.get("MATIEC_PATH")
    cands: list[Path] = []
    if env:
        p = Path(env).expanduser()
        cands += [p, p / "iec2c", p / "iec2c.exe"]
    root = _repo_root()
    cands += [root / "tools" / "matiec" / "iec2c", root / "tools" / "matiec" / "iec2c.exe"]
    for c in cands:
        if c.is_file() and os.access(c, os.X_OK):
            return c
    w = shutil.which("iec2c")
    return Path(w) if w else None


def _lib_dir(iec2c: Path) -> Path | None:
    env = os.environ.get("MATIEC_LIB")
    for c in ([Path(env)] if env else []) + [
        iec2c.parent / "lib",
        iec2c.parent.parent / "lib",
        Path("/usr/share/matiec/lib"),
        Path("/usr/local/share/matiec/lib"),
    ]:
        if (c / "ieclib.txt").is_file() or (c / "standard_FB.txt").is_file():
            return c
    return None


def builtin_check(code: str) -> list[CompileMessage]:
    try:
        prog = parse(code)
    except STSyntaxError as e:
        return [CompileMessage(e.line, e.col, "error", e.msg, "builtin")]
    return [
        CompileMessage(i.line, 0, "error" if i.severity == "ERROR" else "warning", i.message, "builtin")
        for i in analyze(prog)
    ]


def compile_check(code: str, use_matiec: bool = True, timeout: float = 20.0) -> CompileResult:
    """Compile-check Structured Text. Always also runs the built-in analyzer
    (the simulator needs it), but matiec's verdict is authoritative when present."""
    builtin = builtin_check(code)
    iec2c = find_iec2c() if use_matiec else None
    if iec2c is None:
        errs = [m for m in builtin if m.severity == "error"]
        note = (
            "matiec disabled - used the built-in parser/analyzer."
            if not use_matiec
            else "matiec (iec2c) not found - used the built-in parser/analyzer instead. "
            "Run scripts/build_matiec.sh or set MATIEC_PATH for full IEC 61131-3 checking."
        )
        return CompileResult(not errs, "builtin", builtin, note)
    lib = _lib_dir(iec2c)
    with tempfile.TemporaryDirectory(prefix="plcwright-") as tmp:
        src = Path(tmp) / "program.st"
        src.write_text(code, encoding="utf-8")
        out = Path(tmp) / "out"
        out.mkdir()
        cmd = [str(iec2c)] + (["-I", str(lib)] if lib else []) + ["-T", str(out), str(src)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return CompileResult(False, "matiec", [CompileMessage(0, 0, "error", "matiec timed out", "matiec")])
        except OSError as e:
            errs = [m for m in builtin if m.severity == "error"]
            return CompileResult(not errs, "builtin", builtin, f"could not run matiec ({e}); used built-in checker")
        raw = (proc.stdout + proc.stderr).replace(str(src), "program.st").replace(tmp, "<tmp>")
    msgs = []
    for m in _ERR_RE.finditer(raw):
        msgs.append(
            CompileMessage(
                int(m.group("l1")), int(m.group("c1") or 0), m.group("kind").lower(), m.group("msg").strip(), "matiec"
            )
        )
    if proc.returncode != 0 and not msgs:
        text = " ".join(line for line in raw.splitlines() if line.strip() and "Bailing out" not in line)
        msgs.append(CompileMessage(0, 0, "error", text or f"matiec failed (exit {proc.returncode})", "matiec"))
    # Built-in findings that matiec accepts (e.g. FB/feature limits of the simulator) are still useful.
    sim_limits = [
        CompileMessage(m.line, m.column, "warning", f"simulator: {m.message}", "builtin")
        for m in builtin
        if proc.returncode == 0 and m.severity == "error"
    ]
    return CompileResult(
        proc.returncode == 0, "matiec", msgs + sim_limits, "compiled with matiec iec2c (IEC 61131-3)", raw.strip()
    )
