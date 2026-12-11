"""matiec discovery after pip install, the install hint and `plcwright install-matiec` (no real build)."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from plcwright.cli import main
from plcwright.compiler import install as inst
from plcwright.compiler import matiec


def fake_exe(path: Path, native: bool = True) -> Path:
    """An executable stub; on Windows named ``iec2c.exe`` so PATH lookup works like the real thing."""
    if native and os.name == "nt" and path.suffix == "":
        path = path.with_suffix(".exe")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    """No matiec anywhere: empty PATH, no env vars, no source checkout, no common dirs."""
    monkeypatch.delenv("MATIEC_PATH", raising=False)
    monkeypatch.setenv("PLCWRIGHT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    monkeypatch.setattr(matiec, "_repo_root", lambda: tmp_path / "checkout")
    monkeypatch.setattr(matiec, "_COMMON_DIRS", (str(tmp_path / "opt-matiec"),))
    return tmp_path


def test_nothing_found(isolated):
    assert matiec.find_iec2c() is None
    assert matiec.compile_check("PROGRAM p\nEND_PROGRAM\n").backend == "builtin"


def test_user_data_dir_install_is_found(isolated):
    exe = fake_exe(isolated / "data" / "matiec" / "iec2c")
    assert matiec.find_iec2c() == exe


def test_path_and_common_dirs_and_env(isolated, monkeypatch):
    common = fake_exe(isolated / "opt-matiec" / "iec2c")
    assert matiec.find_iec2c() == common
    on_path = fake_exe(isolated / "empty-path" / "iec2c")
    assert matiec.find_iec2c() == on_path  # PATH beats the common folders
    env = fake_exe(isolated / "custom" / "iec2c")
    monkeypatch.setenv("MATIEC_PATH", str(env.parent))
    assert matiec.find_iec2c() == env  # the env var beats everything


def test_non_executable_files_are_ignored(isolated):
    p = isolated / "data" / "matiec" / "iec2c"
    p.parent.mkdir(parents=True)
    p.write_text("not executable")
    p.chmod(0o644)
    if os.access(p, os.X_OK):  # pragma: no cover - e.g. running as root on some filesystems
        pytest.skip("filesystem reports every file as executable")
    assert matiec.find_iec2c() is None


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        ("linux", {"XDG_DATA_HOME": "/x/share"}, Path("/x/share/plcwright")),
        ("darwin", {}, Path.home() / "Library" / "Application Support" / "plcwright"),
        ("win32", {"LOCALAPPDATA": "C:/Users/u/AppData/Local"}, Path("C:/Users/u/AppData/Local/plcwright")),
    ],
)
def test_user_data_dir_per_platform(monkeypatch, platform, env, expected):
    monkeypatch.delenv("PLCWRIGHT_DATA_DIR", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(matiec.sys, "platform", platform)
    assert matiec.user_data_dir() == expected


@pytest.mark.parametrize(("platform", "needle"), [("linux", "apt-get"), ("darwin", "brew"), ("win32", "WSL")])
def test_install_hint(monkeypatch, platform, needle):
    monkeypatch.setattr(matiec.sys, "platform", platform)
    assert needle in matiec.install_hint()


def test_windows_candidates_include_beremiz(monkeypatch, isolated):
    monkeypatch.setattr(matiec.sys, "platform", "win32")
    monkeypatch.setattr(matiec.shutil, "which", lambda name: None)
    monkeypatch.setenv("ProgramFiles", str(isolated / "pf"))
    exe = fake_exe(isolated / "pf" / "Beremiz" / "matiec" / "iec2c.exe")
    assert exe in matiec.candidate_paths()


def test_doctor_prints_the_hint(isolated, capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "not found" in out and "plcwright install-matiec" in out


# --------------------------------------------------------------------------- install-matiec


class FakeRun:
    def __init__(self, dest: Path, fail: str = "") -> None:
        self.cmds: list[list[str]] = []
        self.dest, self.fail = dest, fail

    def __call__(self, cmd, cwd=None, capture_output=True, text=True):
        self.cmds.append(cmd)
        if self.fail and cmd[0] == self.fail:
            return subprocess.CompletedProcess(cmd, 2, "checking...\n", "error: bison too old\n")
        if cmd[0] == "git":
            (Path(cmd[-1]) / ".git").mkdir(parents=True)
        if cmd[0] == "make":
            fake_exe(Path(cwd) / "iec2c", native=False)
        return subprocess.CompletedProcess(cmd, 0, "", "")


def have_all(name):
    return f"/usr/bin/{name}"


def test_install_builds_into_the_user_data_dir(isolated, monkeypatch):
    monkeypatch.setattr(inst.sys, "platform", "linux")
    dest = isolated / "data" / "matiec"
    run = FakeRun(dest)
    exe = inst.install_matiec(run=run, which=have_all, log=lambda s: None)
    assert exe == dest / "iec2c"
    if os.name != "nt":
        assert matiec.find_iec2c() == exe
    assert [c[0] for c in run.cmds] == ["git", "autoreconf", "./configure", "make"]
    # a second run reuses the checkout (no clone)
    run2 = FakeRun(dest)
    inst.install_matiec(run=run2, which=have_all, log=lambda s: None)
    assert [c[0] for c in run2.cmds] == ["autoreconf", "./configure", "make"]


def test_install_with_ref_and_custom_dest(tmp_path, monkeypatch):
    monkeypatch.setattr(inst.sys, "platform", "linux")
    run = FakeRun(tmp_path / "m")
    inst.install_matiec(tmp_path / "m", ref="v1.0", run=run, which=have_all, log=lambda s: None)
    assert run.cmds[0][:5] == ["git", "clone", "--depth", "1", "--branch"]


def test_install_reports_missing_tools_and_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(inst.sys, "platform", "linux")
    with pytest.raises(inst.InstallError, match=r"bison.*C\+\+ compiler"):
        inst.install_matiec(tmp_path / "m", which=lambda n: None if n in ("bison", "g++", "clang++", "c++") else n)
    with pytest.raises(inst.InstallError, match="bison too old"):
        inst.install_matiec(
            tmp_path / "m", run=FakeRun(tmp_path / "m", fail="./configure"), which=have_all, log=lambda s: None
        )
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "file.txt").write_text("x")
    with pytest.raises(inst.InstallError, match="not a matiec checkout"):
        inst.install_matiec(tmp_path / "busy", run=FakeRun(tmp_path), which=have_all, log=lambda s: None)

    class NoExe(FakeRun):
        def __call__(self, cmd, cwd=None, **kw):
            if cmd[0] == "make":
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return super().__call__(cmd, cwd=cwd, **kw)

    with pytest.raises(inst.InstallError, match="was not created"):
        inst.install_matiec(tmp_path / "n", run=NoExe(tmp_path / "n"), which=have_all, log=lambda s: None)
    monkeypatch.setattr(inst.sys, "platform", "win32")
    with pytest.raises(inst.InstallError, match="WSL"):
        inst.install_matiec(tmp_path / "w", which=have_all)


def test_cli_install_matiec(isolated, monkeypatch, capsys):
    calls = {}

    def fake(dest, ref=""):
        calls.update(dest=dest, ref=ref)
        return fake_exe(isolated / "data" / "matiec" / "iec2c")

    monkeypatch.setattr(inst, "install_matiec", fake)
    assert main(["install-matiec", "--ref", "main"]) == 0
    assert calls == {"dest": None, "ref": "main"} and "ok:" in capsys.readouterr().out

    monkeypatch.setattr(inst, "install_matiec", lambda dest, ref="": fake_exe(isolated / "elsewhere" / "iec2c"))
    assert main(["install-matiec", "--dest", str(isolated / "elsewhere")]) == 0
    assert "MATIEC_PATH=" in capsys.readouterr().out

    def broken(dest, ref=""):
        raise inst.InstallError("missing build tools: flex")

    monkeypatch.setattr(inst, "install_matiec", broken)
    assert main(["install-matiec"]) == 1
    assert "missing build tools" in capsys.readouterr().err
