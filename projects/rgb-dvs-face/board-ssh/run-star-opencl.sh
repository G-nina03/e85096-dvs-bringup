#!/bin/sh
# Run on the Debian project board after reaching it through the COM5 board's SSH.
set -eu
mode=${1:-buffer}
precision=${2:-2}
tune=${3:-fast}
case "$mode" in image|buffer) ;; *) exit 2 ;; esac
case "$precision" in 0|1|2) ;; *) exit 2 ;; esac
case "$tune" in fast|wide) ;; *) exit 2 ;; esac
cd "$HOME/.e850-star"
test -f mnn-opencl-runtime/libMNN_CL.so
test -f vendor-probe/libMali-khadas-r44.so
export LD_LIBRARY_PATH="$PWD/mnn-opencl-runtime:/home/philip/gpu/mesa-kbase/lib"
export OCL_ICD_VENDORS="$PWD/mnn-opencl-runtime/mali.icd"
export E850_OPENCL_MODE="$mode" E850_OPENCL_TUNE="$tune" E850_MNN_TRACE=1
unset LD_PRELOAD E850_MNN_DETAIL E850_MNN_PROFILE E850_MNN_STATS
tag="opencl-$mode-$precision-$tune"
rm -f "$tag.exit"
set +e
timeout 300 ./mnn-opencl-runtime/bench-star-mnn star-wflw-98.mnn \
    mnn-opencl-runtime/star-input.f32 mnn-opencl-runtime/star-landmarks.f32 3 5 "$precision" \
    >"$tag.log" 2>&1
status=$?
printf '%s\n' "$status" >"$tag.exit"
tail -n 8 "$tag.log"
exit "$status"
