#!/bin/sh
# Build _tss_fastsim.pyd for Windows (x64) on Linux (MinGW-w64).
#   PYDIR: where the Windows Python is extracted (contains include and python3XX.dll)
#   PYVER: e.g. 313
set -e
SRC=${SRC:-$(dirname "$0")/fastsim_src}
PYDIR=$1; PYVER=$2; OUT=${3:-.}
CC=x86_64-w64-mingw32-gcc
$CC -O3 -flto -shared -I"$PYDIR/include" -I"$SRC" \
  -Wno-unused-parameter -Wno-sign-compare \
  "$SRC/_tss_fastsim.c" "$SRC/fs_hle.c" "$SRC/fs_dec.c" "$SRC/m68kcpu.c" "$SRC/m68kops.c" "$SRC/m68kdasm.c" "$SRC/softfloat/softfloat.c" \
  "$PYDIR/python$PYVER.dll" -static-libgcc -s \
  -o "$OUT/_tss_fastsim.cp$PYVER-win_amd64.pyd"
echo built "$OUT/_tss_fastsim.cp$PYVER-win_amd64.pyd"
