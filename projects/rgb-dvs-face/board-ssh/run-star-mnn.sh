#!/bin/sh
set -eu
backend=${1:?backend required}
precision=${2:-0}
case "$backend:$precision" in 0:0|6:0|6:1) ;; *) exit 2 ;; esac
cd "$HOME/.e850-star"
tag="mnn-$backend-$precision"
rm -f "$tag.exit"
gpu=/home/philip/gpu/mesa-kbase/lib
export EGL_PLATFORM=surfaceless
export LD_LIBRARY_PATH="$PWD/mnn-runtime:$gpu"
export LIBGL_DRIVERS_PATH="$gpu/dri"
export LD_PRELOAD="$gpu/libpanfrost_kbase_drm_shim.so"
export E850_MNN_TRACE=1
set +e
timeout 240 ./mnn-runtime/bench-star-mnn star-wflw-98.mnn \
    mnn-runtime/star-input.f32 mnn-runtime/star-landmarks.f32 "$backend" 5 "$precision" \
    > "$tag.log" 2>&1
status=$?
printf '%s\n' "$status" > "$tag.exit"
exit "$status"
