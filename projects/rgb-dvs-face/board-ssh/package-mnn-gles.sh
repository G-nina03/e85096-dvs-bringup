#!/bin/sh
set -eu
cd /mnt/c/Users/DESKTOP/Desktop/ondevice
toolchain="$PWD/gpu-runtime/toolchain"
source="$PWD/gpu-runtime/MNN-3.0.4"
export TMPDIR="$PWD/gpu-runtime/tmp"
export LD_LIBRARY_PATH="$toolchain/usr/lib/x86_64-linux-gnu"
mkdir -p gpu-runtime/deploy
"$toolchain/usr/bin/aarch64-linux-gnu-g++-12" -O2 -std=c++11 \
    -I"$source/include" -I"$source/source" -I"$source/schema/current" \
    -I"$source/3rd_party/flatbuffers/include" -I"$toolchain/usr/include" \
    board-ssh/bench-star-mnn.cpp -Lgpu-runtime/build-arm64 \
    -L"$toolchain/usr/lib/aarch64-linux-gnu" -lMNN -lGLESv2 -lEGL \
    -Wl,--allow-shlib-undefined '-Wl,-rpath,$ORIGIN' \
    -o gpu-runtime/deploy/bench-star-mnn
cp gpu-runtime/build-arm64/libMNN.so gpu-runtime/deploy/
cp gpu-runtime/star-input.f32 gpu-runtime/star-landmarks.f32 gpu-runtime/deploy/
tar -czf gpu-runtime/mnn-gles-runtime.tar.gz -C gpu-runtime/deploy libMNN.so bench-star-mnn star-input.f32 star-landmarks.f32
ls -l gpu-runtime/mnn-gles-runtime.tar.gz
