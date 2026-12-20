#!/bin/sh
# Exchange one sampled video frame or its overlay through the project SSH link.
set -eu
base=/tmp/ondevice-ssh
peer=fe80::200:fff:fe08:f54c%wlan0
action=${1:-}
exchange() {
    timeout 8 "$base/loader" --library-path "$base" "$base/dbclient" -T -p 22 -i "$base/ina_ed25519" -l ina "$peer" "d=\$(cat ~/.e850-dual/current); exec /usr/bin/python3 -B ~/.e850-dual/dual-hdmi.py '$action' \"\$d\""
}
case "$action" in
    snapshot) exchange </dev/null ;;
    pipe|fusion-pipe)
        terminal=$(stty -g)
        trap 'stty "$terminal"; printf "\nE850_FACE_PIPE_CLOSED\n"' EXIT
        stty raw -echo
        if [ "$action" = fusion-pipe ]; then
            remote='d=$(cat ~/.e850-dual/current); test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c && test ! -e "$d/stopped" && exec /usr/bin/python3 -B ~/.e850-star/fusion-pipe.py "$d"'
        else
            remote='d=$(cat ~/.e850-dual/current); test ! -e "$d/stopped" && exec /usr/bin/python3 -B ~/.e850-dual/dual-hdmi.py face-pipe "$d"'
        fi
        "$base/loader" --library-path "$base" "$base/dbclient" -T -p 22 -i "$base/ina_ed25519" -l ina "$peer" "$remote" 2>"$base/face-pipe.log"
        ;;
    overlay)
        printf '%s' "$2" |
            /opt/e850-hdmi-runtime/python-arm64.sh -B -c 'import base64,sys; sys.stdout.buffer.write(base64.b64decode(sys.stdin.buffer.read(), validate=True))' |
            exchange
        ;;
    *) exit 2 ;;
esac
