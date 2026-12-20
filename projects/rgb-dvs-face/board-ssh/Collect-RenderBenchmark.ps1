param([Parameter(Mandatory)][string]$OutputPath)
$ErrorActionPreference='Stop'
$command='d=/tmp/ondevice-ssh; timeout 50 "$d/loader" --library-path "$d" "$d/dbclient" -T -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 ''s=$(cat ~/.e850-dual/current); i=0; until test -f "$s/stopped"; do i=$((i+1)); test "$i" -lt 45 || exit 1; sleep 1; done; cat "$s/display.log"; cat "$s/frames/replay.log"'' </dev/null'
$encoded=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($command))
$result=& "$PSScriptRoot/Invoke-Com5.ps1" -CommandBase64 $encoded -Seconds 55
$result | Set-Content -LiteralPath $OutputPath
$result -split "`n" | Where-Object {$_ -match 'HDMI draws|CPU \[|COMPLETE p50|WORKER|Traceback|Error|BENCHMARK recorded|E850_DONE'}
