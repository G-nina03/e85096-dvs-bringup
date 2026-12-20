param(
    [ValidateRange(1,8)][int]$DurationSeconds = 8,
    [ValidateRange(0,2)][int]$RawEventsSeconds = 0
)

# Run after the bounded HDMI session starts, before OpenFace occupies COM5.
# Recording begins only when a fresh OpenFace face anchor is present.
$ErrorActionPreference = 'Stop'
if ($RawEventsSeconds -gt $DurationSeconds) { throw 'Raw event duration exceeds capture duration' }
$remote = 'set -eu; test "$(id -un)" = ina; test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c; d=$(cat ~/.e850-dual/current); case "$d" in /run/e850-dual.*) ;; *) exit 3;; esac; test -d "$d/frames"; if test -f "$d/stopped"; then echo EVIDENCE_SESSION_STOPPED; exit 4; fi; test ! -e "$d/frames/evidence.request"; printf ''{"duration_s":DURATION,"raw_events_s":RAW_SECONDS,"wait_for_face":true}\n'' > "$d/frames/evidence.request"; echo EVIDENCE_REQUESTED'
$remote = $remote.Replace('DURATION', [string]$DurationSeconds)
$remote = $remote.Replace('RAW_SECONDS', [string]$RawEventsSeconds)
$command = 'd=/tmp/ondevice-ssh; "$d/loader" --library-path "$d" "$d/dbclient" -T -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 ''' + $remote.Replace("'", "'\''") + ''' </dev/null'
$encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($command))
$result = & (Join-Path $PSScriptRoot 'Invoke-Com5.ps1') -CommandBase64 $encoded -Seconds 20
if ($result -match '(?m)^EVIDENCE_SESSION_STOPPED\s*$') {
    throw 'HDMI session is stopped; evidence capture was not requested'
}
if ($result -notmatch 'EVIDENCE_REQUESTED' -or $result -notmatch 'E850_DONE_0') {
    throw "Evidence request was not accepted: $result"
}
[pscustomobject]@{ DurationSeconds = $DurationSeconds; RawEventsSeconds = $RawEventsSeconds; WaitForFace = $true }
