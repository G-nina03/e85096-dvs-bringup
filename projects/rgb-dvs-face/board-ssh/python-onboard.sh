#!/bin/sh
set -eu
base=/tmp/ondevice-ssh
runtime=/opt/e850-hdmi-runtime/pyarm
export PYTHONHOME="$runtime/usr"
export PYTHONPATH="$runtime/usr/lib/python3.10/site-packages"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
exec "$base/loader" --library-path "$base:$base/onboard:$runtime/lib/aarch64-linux-gnu:$runtime/usr/lib/aarch64-linux-gnu" "$runtime/usr/bin/python3.10" "$@"
