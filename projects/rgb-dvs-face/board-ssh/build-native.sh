#!/bin/sh
# Run on a prepared Linux host. CC may be a native or arm64 cross C compiler.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
: "${CC:=aarch64-linux-gnu-gcc}"
mkdir -p build/native build/tmp
export TMPDIR="$root/build/tmp"
"$CC" -O3 -shared -fPIC board-ssh/dvs-fast.c -o build/native/libdvs-fast.so -lm
"$CC" -O3 -shared -fPIC board-ssh/resize-xrgb.c -o build/native/libresize-xrgb.so
"$CC" -O2 sensor-roi/check-contract.c -o build/native/check-roi-contract
printf '%s\n' 'Built native helpers; outputs target the architecture selected by CC.'
