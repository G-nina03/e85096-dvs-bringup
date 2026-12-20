#!/bin/sh
# Run from the existing board's interactive COM5 shell.
set -eu
d=/tmp/ondevice-ssh
case "${1:-12}" in
    12|60) seconds=${1:-12} ;;
    *) echo "Usage: sh /tmp/ondevice-ssh/test-dvs.sh [12|60]" >&2; exit 2 ;;
esac
run_id=$(cat /proc/sys/kernel/random/uuid)
if [ "${2:-}" = both ]; then
    test "$seconds" = 60
    both_dir=$(mktemp -d /tmp/e850-both.XXXXXX)
    echo "Simultaneous test logs: $both_dir (ID $run_id)"
    (
        echo "$run_id" > "$both_dir/id"
        echo "Waiting for the first DVS frames"
        attempt=0
        while ! timeout 6 "$d/loader" --library-path "$d" "$d/dbclient" -T -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 "grep -Fq '[dvsview]' ~/dvs-both-$run_id.log" </dev/null >/dev/null 2>&1; do
            attempt=$((attempt + 1))
            test "$attempt" -lt 55 || exit 1
            sleep 2
        done
        cd /opt/e850-hdmi-runtime
        timeout 55 ./python-arm64.sh ov5647-cap.py --live -W 640 -H 480 -n 1800 -t 5 > "$both_dir/ov.log" 2>&1 &
        capture_pid=$!
        count=0
        while kill -0 "$capture_pid" 2>/dev/null; do
            count=$((count + 1))
            frames=$(awk '/live:/{n=$4} END{print n+0}' "$both_dir/ov.log")
            printf 'Probe %s OV_frames=%s\n' "$count" "$frames"
            timeout 6 "$d/loader" --library-path "$d" "$d/dbclient" -T -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 "printf 'DVS windows='; grep -Fc '[dvsview]' ~/dvs-both-$run_id.log; grep -F '[dvsview]' ~/dvs-both-$run_id.log | tail -1" </dev/null || echo SSH_PROBE_FAILED
            sleep 5
        done
        wait "$capture_pid"
        echo BOTH_OV_STOPPED
    ) </dev/null > "$both_dir/ssh.log" 2>&1 &
fi
remote=$(cat <<'REMOTE'
set -eu
test "$(id -un)" = ina
test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c
grep -qi s5krc /sys/bus/i2c/devices/7-0010/name
umask 077
sudo -v
if [ "$both" = yes ]; then
    log="$HOME/dvs-both-$run_id.log"
else
    log=$(mktemp "$HOME/dvs-check.XXXXXXXX")
fi
echo "Test log: $log"
sudo -n /bin/bash -s -- "$seconds" 2>&1 <<'CHECK' | tee "$log"
set -eu
cd /usr/local/bin
if systemctl is-active --quiet dvslive || pgrep -f "^([^ ]*python[0-9.]* )?([^ ]*/)?ov5647-cap[.]py( |$)" >/dev/null; then
    echo "Camera in use, skipping test"
    exit 1
fi
declare -A saved=()
restore() {
    for p in "${!saved[@]}"; do printf "%s\n" "${saved[$p]}" > "$p" || echo "Could not restore $p"; done
}
trap restore EXIT
change() {
    saved[$1]=$(cat "$1")
    printf "%s\n" "$2" > "$1"
}
for x in mif int cam; do
    for f in /sys/class/devfreq/*_"$x"; do
        change "$f/min_freq" "$(cat "$f/max_freq")"
    done
done
/sbin/modprobe fimc-is
/sbin/modprobe is-cis-s5krc1s
sleep 1
readlink /sys/bus/i2c/devices/7-0010/driver
ls -l /dev/video102 /dev/video214 /dev/fb0
change /sys/module/fimc_is/parameters/e850_csi_err_stop 0
change /sys/module/fimc_is/parameters/e850_csi_crc_keep 1
change /sys/module/is_cis_s5krc1s/parameters/margin 17
change /sys/module/is_cis_s5krc1s/parameters/flush_us 50
rc=0
echo "DVS live for $1 seconds. Allow another 10 seconds to stop."
timeout --signal=TERM --kill-after=15s "${1}s" /usr/bin/python3 -u ./ov5647-cap.py --live --raw8 -W 8192 -H 127 -n 0 -b 8 -B 16 -t 3 --fps 30 --need-sensor --ctl 0 || rc=$?
echo "Capture exit $rc (124 = ${1}s timer)"
CHECK
echo "DVS check finished"
REMOTE
)
both=no
[ "${2:-}" != both ] || both=yes
exec timeout 210 "$d/loader" --library-path "$d" "$d/dbclient" -t -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 "seconds=$seconds; run_id=$run_id; both=$both; $remote"
