param([string]$Output = (Join-Path $PSScriptRoot 'fusion-snapshot.npz'),
      [switch]$RetryExisting,
      [ValidatePattern('^cal-[a-zA-Z0-9-]+/[1-3]\.npz$')][string]$CalibrationPair,
      [ValidatePattern('^[a-zA-Z0-9_.-]+$')][string]$OriginalProjectFile)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$destination = [IO.Path]::GetFullPath($Output)
if (!$destination.StartsWith("$root\", [StringComparison]::OrdinalIgnoreCase)) { throw 'Project output required' }
$port = [IO.Ports.SerialPort]::new('COM5',115200)
$port.DtrEnable = $true
$port.ReadBufferSize = 8388608
$port.WriteTimeout = 5000
try {
    $port.Open()
    $port.Write("`r")
    $greeting = ''
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Milliseconds 100
        $greeting += $port.ReadExisting()
        if ($greeting -match '/ #') { break }
    }
    if ($greeting -notmatch '/ #') { throw 'COM5 shell is busy; close PuTTY/OpenFace first' }
    $remote = 'set -eu; test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c; d=$(cat ~/.e850-dual/current); f=$d/frames/fusion-snapshot.npz; '
    if ($CalibrationPair) {
        $remote += 'f=$d/frames/' + $CalibrationPair + '; '
    } elseif (!$RetryExisting) {
        $remote += 'rm -f "$f"; touch "$d/frames/fusion-snapshot.request"; i=0; until test -f "$f"; do i=$((i+1)); test "$i" -lt 40; sleep .2; done; '
    }
    # Pace the COM5 stream and verify the complete packet before publishing.
    $remote += 'echo FUSION_DATA_BEGIN; sha256sum "$f"; base64 -w 8192 "$f" | while read -r line; do echo "$line"; sleep .02; done; echo FUSION_DATA_END'
    $command = 'd=/tmp/ondevice-ssh; timeout 85 "$d/loader" --library-path "$d" "$d/dbclient" -T -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 ''' + $remote.Replace("'","'\''") + ''' </dev/null'
    if ($OriginalProjectFile) {
        $command = 'f=/tmp/ondevice-ssh/' + $OriginalProjectFile + '; echo FUSION_$(echo DATA_BEGIN); sha256sum "$f"; /opt/e850-hdmi-runtime/python-arm64.sh -B -c ''import base64,sys; base64.encode(sys.stdin.buffer,sys.stdout.buffer)'' < "$f"; echo FUSION_$(echo DATA_END)'
    }
    $wrapped = 't=$(stty -g); stty raw -echo; ' + $command + '; stty "$t"; echo FUSION_$(echo SHELL_READY)'
    $port.Write($wrapped + "`r")
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $result = ''
    while ($watch.Elapsed.TotalSeconds -lt 95) {
        Start-Sleep -Milliseconds 10
        $result += $port.ReadExisting()
        if ($result.Length -gt 3000000) { throw 'Oversized calibration snapshot' }
        if (($result -match '(?m)^FUSION_DATA_END\r?$') -and
            ($result -match '(?m)^FUSION_SHELL_READY\r?$')) { break }
    }
    $match = [regex]::Match($result, '(?ms)^FUSION_DATA_BEGIN\r?\n([a-f0-9]{64})[^\n]*\n(.*?)^FUSION_DATA_END\r?$')
    if (!$match.Success) {
        $diagnostic = ($result -split "`n" | Where-Object { $_.Length -lt 350 -and $_ -notmatch '^[A-Za-z0-9+/=\r]+$' } | Select-Object -Last 8) -join "`n"
        throw "Calibration snapshot did not arrive; received $($result.Length) characters. $diagnostic"
    }
    $bytes = [Convert]::FromBase64String($match.Groups[2].Value)
    $actual = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
    if ($actual -ne $match.Groups[1].Value) { throw "Snapshot checksum mismatch: $($bytes.Length) bytes; expected $($match.Groups[1].Value), received $actual" }
    [IO.File]::WriteAllBytes($destination, $bytes)
    [pscustomobject]@{ File=$destination; Bytes=$bytes.Length; Sha256=$actual }
} finally { $port.Dispose() }
