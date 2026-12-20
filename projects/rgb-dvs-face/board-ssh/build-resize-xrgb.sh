#!/bin/sh
set -eu
cd /mnt/c/Users/DESKTOP/Desktop/ondevice
export TMPDIR="$PWD/gpu-runtime/tmp"
export LD_LIBRARY_PATH="$PWD/gpu-runtime/toolchain/usr/lib/x86_64-linux-gnu"
gpu-runtime/toolchain/usr/bin/aarch64-linux-gnu-g++-12 -O3 -x c -shared -fPIC \
    -Igpu-runtime/toolchain/usr/aarch64-linux-gnu/include \
    -Lgpu-runtime/toolchain/usr/lib/aarch64-linux-gnu \
    board-ssh/resize-xrgb.c -o board-ssh/libresize-xrgb.so
