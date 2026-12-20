#!/bin/sh
# Run from the existing board's COM5 shell. The only network connection is Debian SSH.
set -eu
base=/tmp/ondevice-ssh
cd /opt/e850-hdmi-runtime
peer=fe80::200:fff:fe08:f54c%wlan0
keep=0
[ "${1:-}" != keep ] || keep=1
eco=0
fusion_async=2
capture_height=127
capture_buffers=8
leader_buffers=16
benchmark=0
rgb_process=1
native_render=1
ram_render=0
cpu_isolated=0
dvs_fast=1
cpu_boost=1
session_seconds=120
onboard=0
ov_replay=0
case "${1:-}" in
    onboard) onboard=1; session_seconds=900;;
    onboard-bench) onboard=1; ov_replay=1; session_seconds=75;;
    pc-bench) ov_replay=1; session_seconds=75;;
    preview) session_seconds=900;;
    legacy) fusion_async=0; rgb_process=0; native_render=0; dvs_fast=0; cpu_boost=0;;
    fast) capture_buffers=4; leader_buffers=8;;
    bench-legacy) benchmark=1; fusion_async=0; rgb_process=0; native_render=0; dvs_fast=0; cpu_boost=0;;
    bench-async) benchmark=1; rgb_process=0; native_render=0; dvs_fast=0; cpu_boost=0;;
    bench-fast) benchmark=1; rgb_process=0; native_render=0; capture_buffers=4; leader_buffers=8; dvs_fast=0; cpu_boost=0;;
    bench-rgb) benchmark=1; rgb_process=1; native_render=0; dvs_fast=0; cpu_boost=0;;
    bench-priority-boost) benchmark=1; rgb_process=1; native_render=1; dvs_fast=1; cpu_boost=1;;
    bench-priority) benchmark=1; rgb_process=1; native_render=1; dvs_fast=1; cpu_boost=0;;
    bench-isolated) benchmark=1; rgb_process=1; native_render=1; cpu_isolated=1; dvs_fast=0; cpu_boost=0;;
    bench-ram) benchmark=1; rgb_process=1; native_render=1; ram_render=1; dvs_fast=0; cpu_boost=0;;
    bench-native) benchmark=1; rgb_process=1; native_render=1; dvs_fast=0; cpu_boost=0;;
    bench-thread) benchmark=1; fusion_async=1; rgb_process=0; native_render=0; dvs_fast=0; cpu_boost=0;;
esac
# The user retired the eco trial after short DVS buffers on 2026-12-20.
# Accept the old argument as an alias for the working clock configuration.
ssh_board() {
    mode=$1
    shift
    "$base/loader" --library-path "$base" "$base/dbclient" "$mode" -p 22 -i "$base/ina_ed25519" -l ina "$peer" "$@"
}
soc_max_temp_milli() {
    max=0
    for file in /sys/class/thermal/thermal_zone*/temp; do
        [ -r "$file" ] || continue
        temp=$(cat "$file") || return 1
        case "$temp" in ''|*[!0-9]*) return 1;; esac
        [ "$temp" -le "$max" ] || max=$temp
    done
    [ "$max" -gt 0 ] || return 1
    printf '%s\n' "$max"
}
if [ "${1:-}" = check ]; then
    ssh_board -T 'test "$(id -un)" = ina && echo DEBIAN_SSH_OK' </dev/null
    exit
fi
if [ "${1:-}" = stop ]; then
    ssh_board -T 'd=$(cat ~/.e850-dual/current); case "$d" in /run/e850-dual.*) touch "$d/frames/stop";; *) exit 1;; esac' </dev/null
    exit
fi
program_hash=$(sha256sum "$base/dual-hdmi.py")
program_hash=${program_hash%% *}
codec_hash=$(sha256sum "$base/libturbojpeg.so.0")
codec_hash=${codec_hash%% *}
ssh_board -T "set -eu; umask 077; mkdir -p ~/.e850-star; cat > ~/.e850-star/libturbojpeg.so.0.part; echo '$codec_hash  '"\$HOME/.e850-star/libturbojpeg.so.0.part" | sha256sum -c -; mv ~/.e850-star/libturbojpeg.so.0.part ~/.e850-star/libturbojpeg.so.0" < "$base/libturbojpeg.so.0"
ssh_board -T "set -eu; umask 077; mkdir -p ~/.e850-dual; cat > ~/.e850-dual/dual-hdmi.in; echo '$program_hash  '"\$HOME/.e850-dual/dual-hdmi.in" | sha256sum -c -; mv ~/.e850-dual/dual-hdmi.in ~/.e850-dual/dual-hdmi.py" < "$base/dual-hdmi.py"
remote=$(cat <<'REMOTE'
set -eu
test "$(id -un)" = ina
test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c
grep -qi s5krc /sys/bus/i2c/devices/7-0010/name
soc_max_temp_milli() {
    max=0
    for file in /sys/class/thermal/thermal_zone*/temp; do
        [ -r "$file" ] || continue
        temp=$(cat "$file") || return 1
        case "$temp" in ''|*[!0-9]*) return 1;; esac
        [ "$temp" -le "$max" ] || max=$temp
    done
    [ "$max" -gt 0 ] || return 1
    printf '%s\n' "$max"
}
umask 077
sudo -v
previous=$(cat "$HOME/.e850-dual/current" 2>/dev/null || true)
case "$previous" in
    /run/e850-dual.[A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9])
        if [ -d "$previous/frames" ] && [ ! -f "$previous/stopped" ]; then
            touch "$previous/frames/stop"
            n=0
            until [ -f "$previous/stopped" ]; do
                n=$((n + 1))
                if [ "$n" -ge 25 ]; then echo "Old HDMI session has not stopped"; exit 1; fi
                sleep 1
            done
        fi
        ;;
esac
test "$(findmnt -n -o FSTYPE -T /run)" = tmpfs
dual_dir=$(sudo -n /usr/bin/mktemp -d /run/e850-dual.XXXXXXXX)
sudo -n /usr/bin/chgrp ina "$dual_dir"
sudo -n /usr/bin/chmod 0750 "$dual_dir"
sudo -n /usr/bin/install -d -m 0700 -o ina -g ina "$dual_dir/frames"
if [ "$onboard" = 1 ]; then touch "$dual_dir/frames/onboard"; fi
if [ "$fusion_async" != 0 ]; then printf '%s\n' "$fusion_async" > "$dual_dir/frames/fusion-async"; fi
printf '%s\n' "$capture_height" > "$dual_dir/frames/capture-height"
printf '%s %s\n' "$capture_buffers" "$leader_buffers" > "$dual_dir/frames/capture-buffers"
if [ "$benchmark" = 1 ]; then touch "$dual_dir/frames/replay-benchmark"; fi
[ "$rgb_process" = 0 ] || touch "$dual_dir/frames/rgb-process"
[ "$native_render" = 0 ] || touch "$dual_dir/frames/native-render"
[ "$ram_render" = 0 ] || touch "$dual_dir/frames/ram-render"
[ "$cpu_isolated" = 0 ] || touch "$dual_dir/frames/cpu-isolated"
[ "$dvs_fast" = 0 ] || touch "$dual_dir/frames/dvs-fast"
touch "$dual_dir/frames/dvs-flip"
sudo -n /usr/bin/install -m 0640 -o root -g ina /dev/null "$dual_dir/display.log"
worker=$(cat <<'WORKER'
set -eu
exec 9>/run/lock/e850-dual-hdmi.lock
flock -n 9 || { echo "Dual HDMI is already running"; exit 1; }
if systemctl is-active --quiet dvslive || pgrep -f "^([^ ]*python[0-9.]* )?([^ ]*/)?ov5647-cap[.]py( |$)" >/dev/null; then
    echo "Debian board camera is already in use."
    exit 1
fi
dual_dir=$1
source_path=$2
program_hash=$3
keep=$4
eco=$5
cpu_boost=${6:-0}
session_seconds=${7:-120}
declare -A saved=()
restore() {
    for p in "${!saved[@]}"; do printf '%s\n' "${saved[$p]}" > "$p" || echo "Could not restore $p"; done
    printf 'done\n' > "$dual_dir/stopped"
    rm -f -- "$dual_dir/frames/ov.bgr" "$dual_dir/frames/face.json"
}
trap restore EXIT
change() {
    saved[$1]=$(cat "$1")
    printf '%s\n' "$2" > "$1"
}
if [ "$cpu_boost" = 1 ]; then
    for p in /sys/devices/system/cpu/cpufreq/policy*; do
        change "$p/scaling_min_freq" "$(cat "$p/scaling_max_freq")"
        echo "CPU performance floor $p $(cat "$p/scaling_min_freq") kHz"
    done
fi
if [ "$eco" = 0 ]; then
    for x in mif int cam; do
        for f in /sys/class/devfreq/*_"$x"; do change "$f/min_freq" "$(cat "$f/max_freq")"; done
    done
else
    echo 'DVS MIF/INT/CAM governors retained for cool-mode trial'
fi
/sbin/modprobe fimc-is
/sbin/modprobe is-cis-s5krc1s
change /sys/module/fimc_is/parameters/e850_csi_err_stop 0
change /sys/module/fimc_is/parameters/e850_csi_crc_keep 1
change /sys/module/is_cis_s5krc1s/parameters/margin 17
change /sys/module/is_cis_s5krc1s/parameters/flush_us 50
cd /usr/local/bin
# Load the exact bytes whose hash was verified on the existing board.
runner=(/usr/bin/python3)
if [ "$keep" = 0 ]; then
    runner=(/usr/bin/timeout --signal=TERM --kill-after=20s "${session_seconds}s" "${runner[@]}")
fi
run_display() {
    "${runner[@]}" -B -u -c '
import hashlib, pathlib, sys
program, expected = sys.argv[1:3]
data = pathlib.Path(program).read_bytes()
if hashlib.sha256(data).hexdigest() != expected:
    sys.exit("compositor checksum mismatch")
sys.argv = [program] + sys.argv[3:]
exec(compile(data, program, "exec"), {"__name__": "__main__"})
' "$source_path" "$program_hash" display "$dual_dir"
}
attempts=0
while :; do
    offset=$(stat -c %s "$dual_dir/display.log")
    if run_display; then status=0; else status=$?; fi
    if [ -f "$dual_dir/frames/stop" ]; then exit 0; fi
    if ! tail -c "+$((offset + 1))" "$dual_dir/display.log" | grep -Fq 'timeout: no VC0 frame'; then
        exit "$status"
    fi
    attempts=$((attempts + 1))
    if [ "$attempts" -gt 3 ]; then
        echo 'DVS still timed out after three restarts'
        exit 1
    fi
    echo "DVS timed out; restarting display ($attempts/3)"
    sleep 1
done
WORKER
)
unit=$(basename "$dual_dir" | tr . -)
limit=$((session_seconds + 30))
[ "$keep" = 0 ] || limit=infinity
printf '%s\n' "$worker" | sudo -n /usr/bin/tee "$dual_dir/worker.sh" >/dev/null
sudo -n /usr/bin/systemd-run --collect --unit="$unit" --property=UMask=0027 --property="StandardOutput=append:$dual_dir/display.log" --property=StandardError=inherit --property="RuntimeMaxSec=$limit" /bin/bash "$dual_dir/worker.sh" "$dual_dir" "$HOME/.e850-dual/dual-hdmi.py" "$program_hash" "$keep" "$eco" "$cpu_boost" "$session_seconds"
printf '%s\n' "$dual_dir" > "$HOME/.e850-dual/current"
echo "HDMI session: $dual_dir"
REMOTE
)
ssh_board -t "program_hash=$program_hash; keep=$keep; eco=$eco; fusion_async=$fusion_async; capture_height=$capture_height; capture_buffers=$capture_buffers; leader_buffers=$leader_buffers; benchmark=$benchmark; rgb_process=$rgb_process; native_render=$native_render; ram_render=$ram_render; cpu_isolated=$cpu_isolated; dvs_fast=$dvs_fast; cpu_boost=$cpu_boost; session_seconds=$session_seconds; onboard=$onboard; $remote"
session=$(ssh_board -T 'cat ~/.e850-dual/current' </dev/null)
case "$session" in
    /run/e850-dual.[A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9][A-Za-z0-9]) ;;
    *) echo "Invalid Debian HDMI session path"; exit 1 ;;
esac
sleep 2
ssh_board -T "d='$session'; i=0; until grep -qs '^HDMI ' \"\$d/display.log\"; do i=\$((i+1)); if [ \"\$i\" -ge 20 ] || [ -f \"\$d/stopped\" ]; then cat \"\$d/display.log\"; exit 1; fi; sleep 1; done; grep '^HDMI ' \"\$d/display.log\"" </dev/null
if [ "$benchmark" = 1 ]; then
    ssh_board -T "nohup python3 -B ~/.e850-star/inject-recorded-rgb.py '$session' --source ~/.e850-star/benchmark-rgb-reference.npz --seconds 35 >'$session/frames/replay.log' 2>&1 </dev/null &" </dev/null
    echo "Recorded RGB plus live DVS benchmark: 35 seconds; no new RGB camera capture."
    exit 0
fi
if [ "$ov_replay" = 0 ]; then
modprobe fimc-is
modprobe is-cis-ov5647
n=0
while pidof ov5647-cap.py >/dev/null 2>&1 || ps | grep -q '[p]ython.*ov-stream[.]py'; do
    n=$((n + 1))
    if [ "$n" -ge 20 ]; then echo "Existing board camera is still in use"; exit 1; fi
    sleep 1
done
if [ ! -f /sys/module/is_cis_ov5647/parameters/roi_bound ]; then
    sh "$base/load-roi-driver.sh"
fi
./python-arm64.sh -B "$base/ov-roi-control.py"
fi
runlog=$(mktemp -d /tmp/e850-hdmi.XXXXXX)
export OV_ONBOARD="$onboard"
ov_program="$base/ov-stream.py"
[ "$ov_replay" = 0 ] || ov_program="$base/onboard/ov-replay.py"
if [ "$onboard" = 1 ]; then
    rm -f "$base/onboard/onboard-stop" "$base/onboard/onboard-input.bin"
    (
        sh "$base/onboard/python-onboard.sh" -B "$base/onboard/ov-onboard.py" 2>"$runlog/models.log" |
            ssh_board -T "exec python3 -B ~/.e850-star/onboard/onboard-gpu.py receive '$session'" 2>"$runlog/model-relay.log"
    ) </dev/null >"$runlog/models-stdout.log" 2>&1 &
    ssh_board -T "nohup env LD_LIBRARY_PATH=\"\$HOME/.e850-star/onboard:\$HOME/.e850-star/mnn-opencl-runtime:/home/philip/gpu/mesa-kbase/lib\" OCL_ICD_VENDORS=\"\$HOME/.e850-star/mnn-opencl-runtime/mali.icd\" XDG_CACHE_HOME=\"\$HOME/.e850-star/cache\" python3 -B ~/.e850-star/onboard/onboard-gpu.py gpu '$session' >'$session/frames/onboard-gpu.log' 2>&1 </dev/null &" </dev/null
fi
OV_HOLD_CPU_MAX=1
[ "$eco" = 0 ] || OV_HOLD_CPU_MAX=0
export OV_HOLD_CPU_MAX
(
    # The OV capture can end on a thermal stop. Always release the Debian
    # camera/HDMI session when its input pipe ends, including on an error.
    set +e
    if [ "$keep" = 1 ]; then
        ./python-arm64.sh "$ov_program"
    else
        if [ "$ov_replay" = 1 ]; then
            timeout -s INT "$((session_seconds - 10))" sh "$base/onboard/python-onboard.sh" "$ov_program"
        else
            timeout -s INT "$((session_seconds - 10))" ./python-arm64.sh "$ov_program"
        fi
    fi 2>"$runlog/ov.log" |
        ssh_board -T "umask 077; exec /usr/bin/python3 -B ~/.e850-dual/dual-hdmi.py relay '$session'" 2>"$runlog/relay.log"
    pipeline_status=$?
    [ "$onboard" = 0 ] || touch "$base/onboard/onboard-stop"
    ssh_board -T "d='$session'; test -d \"\$d/frames\" && touch \"\$d/frames/stop\"" </dev/null >/dev/null 2>&1
    exit "$pipeline_status"
) </dev/null >"$runlog/stdout.log" 2>&1 &
if [ "$keep" = 1 ]; then
    echo "Dual HDMI is running until stopped."
else
    echo "Dual HDMI is running. The session stops automatically after $session_seconds seconds."
fi
echo "Local log directory: $runlog"
