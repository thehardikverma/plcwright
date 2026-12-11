#!/usr/bin/env bash
# Build matiec (the IEC 61131-3 compiler used by OpenPLC) from source into tools/matiec.
# Linux / macOS / WSL. Needs: git, a C++ compiler, make, autoconf, automake, libtool, bison, flex.
#   Debian/Ubuntu: sudo apt-get install -y git build-essential autoconf automake libtool bison flex
#   macOS (Homebrew): brew install autoconf automake libtool bison flex
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${MATIEC_DIR:-$ROOT/tools/matiec}"
REPO="${MATIEC_REPO:-https://github.com/beremiz/matiec.git}"
REF="${MATIEC_REF:-}"

for tool in git make autoreconf bison flex; do
  command -v "$tool" >/dev/null 2>&1 || { echo "error: '$tool' is not installed (see the comment at the top of this script)"; exit 1; }
done
command -v g++ >/dev/null 2>&1 || command -v clang++ >/dev/null 2>&1 || { echo "error: no C++ compiler found"; exit 1; }

# Homebrew's bison is keg-only; prefer it over the old system one on macOS.
if [[ "$(uname)" == "Darwin" ]] && command -v brew >/dev/null 2>&1; then
  export PATH="$(brew --prefix bison)/bin:$(brew --prefix flex)/bin:$PATH"
fi

if [[ ! -d "$DEST/.git" ]]; then
  echo "cloning $REPO -> $DEST"
  git clone --depth 1 ${REF:+--branch "$REF"} "$REPO" "$DEST"
fi
cd "$DEST"
echo "building matiec in $DEST (this takes a minute)..."
autoreconf -i >/dev/null 2>&1
./configure >/dev/null
make -j"$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)" >/dev/null
test -x "$DEST/iec2c"
echo "ok: $DEST/iec2c"
echo "PLCwright finds it automatically in a source checkout; otherwise export MATIEC_PATH=$DEST"
