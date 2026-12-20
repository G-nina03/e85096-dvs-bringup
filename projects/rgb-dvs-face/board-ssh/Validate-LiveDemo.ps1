param(
    [ValidateRange(10,90)][int]$Seconds = 60,
    [switch]$CaptureConfirmed
)

# Wait for the user-authenticated HDMI startup, then attach without delay.
# COM5 and its existing board-to-board SSH connection are the only routes.
$ErrorActionPreference = 'Stop'
if (!$CaptureConfirmed) { throw 'Wait for the user to confirm readiness for this capture, then use -CaptureConfirmed' }
$project = Split-Path -Parent $PSScriptRoot
$log = Join-Path $project ('logs\demo-validation-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log')
$clock = [Diagnostics.Stopwatch]::StartNew()
$command = 'd=/tmp/ondevice-ssh; "$d/loader" --library-path "$d" "$d/dbclient" -T -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 ''s=$(cat ~/.e850-dual/current); test -d "$s/frames" && test ! -f "$s/stopped" && echo DEMO_LIVE_READY'' </dev/null'
$encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($command))
while ($true) {
    $ready = $false
    try {
        $state = & (Join-Path $PSScriptRoot 'Invoke-Com5.ps1') -CommandBase64 $encoded -Seconds 10
        $ready = $state -match '(?m)^DEMO_LIVE_READY\s*$'
    } catch { }
    if ($ready) { break }
    if ($clock.Elapsed.TotalSeconds -ge 300) { throw 'No running HDMI session within five minutes' }
    Start-Sleep -Seconds 2
}
Write-Output "Live validation log: $log"
& (Join-Path $PSScriptRoot 'Request-EvidenceCapture.ps1') -DurationSeconds 8 -RawEventsSeconds 1
& (Join-Path $project 'OpenFace-3.0\Run-OpenFace-Sample.ps1') -Live -FusionPipe -DisplayStatus -Seconds $Seconds -StarBackend onnx -Threads 2 2>&1 | Tee-Object -FilePath $log
