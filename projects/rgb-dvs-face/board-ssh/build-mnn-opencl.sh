#!/bin/sh
set -eu
cd /mnt/c/Users/DESKTOP/Desktop/ondevice
toolchain="$PWD/gpu-runtime/toolchain"
export TMPDIR="$PWD/gpu-runtime/tmp"
export LD_LIBRARY_PATH="$toolchain/usr/lib/x86_64-linux-gnu"
cmake -S gpu-runtime/opencl-plugin -B gpu-runtime/build-opencl \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
    -DCMAKE_CXX_COMPILER="$toolchain/usr/bin/aarch64-linux-gnu-g++-12" \
    -DCMAKE_CXX_FLAGS="-I$toolchain/usr/include" \
    -DCMAKE_SHARED_LINKER_FLAGS="-L$toolchain/usr/lib/aarch64-linux-gnu -Wl,--allow-shlib-undefined"
cmake --build gpu-runtime/build-opencl -j2
sh board-ssh/package-mnn-gles.sh
cp gpu-runtime/build-opencl/libMNN_CL.so gpu-runtime/deploy/
tar -czf gpu-runtime/mnn-opencl-runtime.tar.gz -C gpu-runtime/deploy .
