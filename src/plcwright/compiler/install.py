"""``plcwright install-matiec``: build matiec from source into the per-user data folder.

Uses only git, a C/C++ toolchain, autotools, bison and flex - the same steps as ``scripts/build_matiec.sh``,
but available after ``pip install plcwright`` (the script is not part of the wheel)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .matiec import install_hint, user_data_dir

REPO = "https://github.com/beremiz/matiec.git"
TOOLS = ("git", "make", "autoreconf", "bison", "flex")


class InstallError(RuntimeError):
    pass


Runner = Callable[..., Any]


def missing_tools(which: Callable[[str], str | None] = shutil.which) -> list[str]:
    missing = [t for t in TOOLS if not which(t)]
    if not (which("g++") or which("clang++") or which("c++")):
        missing.append("a C++ compiler (g++ or clang++)")
    return missing


def install_matiec(
    dest: Path | None = None,
    ref: str = "",
    repo: str = REPO,
    run: Runner = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    log: Callable[[str], None] = print,
) -> Path:
    """Clone and build matiec into ``dest`` (default ``<user data dir>/matiec``); returns the ``iec2c`` path."""
    if sys.platform == "win32":
        raise InstallError(install_hint())
    missing = missing_tools(which)
    if missing:
        raise InstallError(f"missing build tools: {', '.join(missing)}. {install_hint()}")
    dest = (dest or user_data_dir() / "matiec").expanduser()

    def step(cmd: Sequence[str], cwd: Path | None = None) -> None:
        log("$ " + " ".join(cmd))
        proc = run(list(cmd), cwd=str(cwd) if cwd else None, capture_output=True, text=True)
        if proc.returncode != 0:
            tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
            raise InstallError(f"`{' '.join(cmd)}` failed (exit {proc.returncode}):\n{tail}")

    if not (dest / ".git").is_dir():
        if dest.exists() and any(dest.iterdir()):
            raise InstallError(f"{dest} exists and is not a matiec checkout; remove it or pass --dest")
        dest.parent.mkdir(parents=True, exist_ok=True)
        step(["git", "clone", "--depth", "1", *(["--branch", ref] if ref else []), repo, str(dest)])
    step(["autoreconf", "-i"], dest)
    step(["./configure"], dest)
    step(["make", f"-j{os.cpu_count() or 2}"], dest)
    exe = dest / "iec2c"
    if not exe.is_file():
        raise InstallError(f"build finished but {exe} was not created")
    return exe
