#!/bin/sh
# Only the OV5647 board reached through COM5; no boot-image or installed-file writes.
set -eu
base=/tmp/ondevice-ssh
param=/sys/module/is_cis_ov5647/parameters
test "$(uname -r)" = 5.10.157
echo '87e913b141798791ffac0768cc047a2121e1f54a8ba1c1c95185df0c288e5aeb  /sys/class/block/mmcblk0/device/cid' | sha256sum -c -
test -f "$base/is-cis-ov5647-roi.ko"
test -f /lib/modules/5.10.157/is-cis-ov5647.ko
test "$(cat /sys/module/is_cis_ov5647/refcnt)" = 0
if ps | grep -q '[p]ython.*ov-stream[.]py\|[p]ython.*probe-ov1080[.]py\|[p]ython.*ov5647-cap[.]py'; then
    echo 'Close the project camera before replacing its module.'
    exit 1
fi
if [ ! -f "$base/is-cis-ov5647-original.ko" ]; then
    cp /lib/modules/5.10.157/is-cis-ov5647.ko "$base/is-cis-ov5647-original.ko"
fi
sha256sum "$base/is-cis-ov5647-original.ko"
rollback() {
    rmmod is_cis_ov5647 2>/dev/null || true
    insmod "$base/is-cis-ov5647-original.ko"
}
rmmod is_cis_ov5647
if ! insmod "$base/is-cis-ov5647-roi.ko"; then
    rollback
    echo 'ROI load failed; original CIS module restored.'
    exit 1
fi
if [ "$(cat "$param/roi_bound" 2>/dev/null)" != Y ]; then
    rollback
    echo 'ROI device binding failed; original CIS module restored.'
    exit 1
fi
echo '320,120,1280,960' > "$param/roi"
test "$(cat "$param/roi")" = 320,120,1280,960
echo 'ROI_DRIVER_READY'
cat "$param/roi" "$param/roi_applied"
