#!/bin/sh
# Linux から Windows（x64）用の _tss_fastsim.pyd を作る（MinGW-w64）。
#   PYDIR: Windows 版 Python の展開先（include と python3XX.dll がある所）
#   PYVER: 313 など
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
