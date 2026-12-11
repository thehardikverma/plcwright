"""Rename the project in one go (package, CLI command, env-var prefix, docs).

    python scripts/rename_project.py NewName          # e.g. "CellPilot"

Rewrites `<old>` (lower case: package / CLI), `<Old>` (display name) and
`<OLD>_` (environment variable prefix) in all tracked text files and moves
src/<old> to src/<new>. Review `git diff` afterwards.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OLD_DISPLAY = "PLCwright"
TEXT_EXT = {
    ".py",
    ".md",
    ".toml",
    ".yml",
    ".yaml",
    ".html",
    ".js",
    ".css",
    ".txt",
    ".example",
    ".st",
    ".cfg",
    ".sh",
    ".svg",
    ".json",
    "",
}


def main() -> None:
    if len(sys.argv) != 2 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]+", sys.argv[1]):
        sys.exit("usage: python scripts/rename_project.py NewName   (letters and digits only)")
    new_display = sys.argv[1]
    old, new = OLD_DISPLAY.lower(), new_display.lower()
    pairs = [(OLD_DISPLAY, new_display), (f"{old.upper()}_", f"{new.upper()}_"), (old, new)]
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    for rel in files:
        p = ROOT / rel
        if p.suffix not in TEXT_EXT and p.name not in ("Dockerfile", "NOTICE", ".gitignore", ".dockerignore"):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        out = text
        for a, b in pairs:
            out = out.replace(a, b)
        if out != text:
            p.write_text(out, encoding="utf-8")
            print("updated", rel)
    src_old, src_new = ROOT / "src" / old, ROOT / "src" / new
    if src_old.exists():
        subprocess.run(["git", "mv", str(src_old), str(src_new)], cwd=ROOT, check=False)
        if src_old.exists():  # not tracked by git yet
            src_old.rename(src_new)
        print(f"moved src/{old} -> src/{new}")
    print("done - run `pip install -e .[dev]` and `pytest`")


if __name__ == "__main__":
    main()
