#!/bin/sh
set -eu
cd /mnt/c/Users/DESKTOP/Desktop/ondevice
tc="$PWD/gpu-runtime/toolchain"
export TMPDIR="$PWD/gpu-runtime/tmp"
export LD_LIBRARY_PATH="$tc/usr/lib/x86_64-linux-gnu"
mkdir -p gpu-runtime/onboard
"$tc/usr/bin/aarch64-linux-gnu-g++-12" -O3 -shared -fPIC -std=c++14 \
  -I"$tc/usr/include" -Igpu-runtime/MNN-3.0.4/include \
  board-ssh/mnn-bridge.cpp -Lgpu-runtime/build-arm64 -lMNN -ldl \
  -L"$tc/usr/lib/aarch64-linux-gnu" -Wl,--allow-shlib-undefined \
  '-Wl,-rpath,$ORIGIN' -o gpu-runtime/onboard/libe850-mnn.so
cp gpu-runtime/build-arm64/libMNN.so gpu-runtime/onboard/
for f in libEGL.so.1 libGLESv2.so.2; do cp -L "$tc/usr/lib/aarch64-linux-gnu/$f" gpu-runtime/onboard/; done
"$tc/usr/bin/aarch64-linux-gnu-readelf" -d gpu-runtime/onboard/libMNN.so | grep NEEDED
