param([switch]$RawEvents, [switch]$HdmiVideo, [switch]$HdmiMetadata, [switch]$HdmiMp4)

# Download the latest bounded recording through COM5 -> existing board -> Debian SSH.
# The output stays under this project's calibration/evidence directory.
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$calibration = Join-Path $project 'calibration'
$destinationDir = Join-Path $calibration 'evidence'
if ((Get-Item -LiteralPath $calibration).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
    throw 'Calibration directory must not be a link'
}
if (!(Test-Path -LiteralPath $destinationDir)) {
    New-Item -ItemType Directory -Path $destinationDir | Out-Null
}
if ((Get-Item -LiteralPath $destinationDir).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
    throw 'Evidence directory must not be a link'
}

if (([int]$RawEvents.IsPresent+[int]$HdmiVideo.IsPresent+[int]$HdmiMetadata.IsPresent+[int]$HdmiMp4.IsPresent) -gt 1) { throw 'Select one artifact type' }
$extension = if ($RawEvents) { 'events.gz' } elseif ($HdmiVideo) { 'mjpg' } elseif ($HdmiMetadata) { 'json' } elseif ($HdmiMp4) { 'mp4' } else { 'npz' }
$prefix = if ($HdmiVideo -or $HdmiMetadata -or $HdmiMp4) { 'hdmi-demo' } else { 'evidence' }
$port = [IO.Ports.SerialPort]::new('COM5', 115200)
$port.DtrEnable = $true
$port.ReadBufferSize = 8388608
$port.ReadTimeout = 30000
$port.WriteTimeout = 10000
$port.NewLine = "`n"
$part = $null
$writer = $null
$complete = $false
try {
    $port.Open()
    $port.Write("`r")
    Start-Sleep -Milliseconds 400
    if ($port.ReadExisting() -notmatch '/ #') { throw 'COM5 BusyBox prompt unavailable' }

    $remote = 'set -eu; test "$(id -un)" = ina; test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c; d=$(cat ~/.e850-dual/current); case "$d" in /run/e850-dual.*) ;; *) exit 3;; esac; f=$(ls -t "$d"/frames/evidence-[0-9]*.EXTENSION 2>/dev/null | head -n 1); test -f "$f"; n=$(basename "$f"); echo EVIDENCE_META "$n" "$(stat -c %s "$f")" "$(sha256sum "$f" | cut -d " " -f 1)"; base64 -w 4096 "$f"; echo EVIDENCE_DATA_END'
    $remote = $remote.Replace('EXTENSION', $extension)
    $remote = $remote.Replace('evidence-[0-9]*', $prefix+'-[0-9]*')
    # Pace large USB-ACM transfers; an unpaced stream lost bytes on this host.
    $remote = $remote.Replace('base64 -w 4096 "$f";', 'base64 -w 4096 "$f" | while read -r line; do echo "$line"; sleep .01; done;')
    $command = 'd=/tmp/ondevice-ssh; timeout 1500 "$d/loader" --library-path "$d" "$d/dbclient" -T -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 ''' + $remote.Replace("'", "'\''") + ''' </dev/null'
    $wrapped = 'test "$(uname -r)" = 5.10.157 || exit 3; t=$(stty -g); stty raw -echo; ' + $command + '; stty "$t"; echo EVIDENCE_SHELL_READY'
    $port.Write($wrapped + "`r")

    $name = $null
    $expected = 0L
    $sha = $null
    $received = 0L
    $ended = $false
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.Elapsed.TotalSeconds -lt 1530) {
        try { $line = $port.ReadLine().Trim() }
        catch [TimeoutException] { continue }
        if (!$name) {
            if ($line -match '^EVIDENCE_META ((?:evidence|hdmi-demo)-[0-9]{8,20}\.(?:npz|events\.gz|mjpg|json|mp4)) ([0-9]+) ([a-f0-9]{64})$') {
                $name = $Matches[1]
                if (!$name.EndsWith('.' + $extension)) { throw 'Unexpected evidence file type' }
                if (!$name.StartsWith($prefix+'-')) { throw 'Unexpected artifact prefix' }
                $expected = [long]$Matches[2]
                $sha = $Matches[3]
                if ($expected -le 0 -or $expected -gt 33554432) {
                    throw "Evidence file too large for COM5 transfer: $expected bytes"
                }
                $part = Join-Path $destinationDir ($name + '.part')
                $writer = [IO.File]::Open($part, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            }
            elseif ($line -eq 'EVIDENCE_SHELL_READY') { throw 'No evidence file exists in the current Debian session' }
            continue
        }
        if ($line -eq 'EVIDENCE_DATA_END') { $ended = $true; break }
        if ($line -notmatch '^[A-Za-z0-9+/]+={0,2}$') { continue }
        $bytes = [Convert]::FromBase64String($line)
        $received += $bytes.Length
        if ($received -gt $expected) { throw 'Evidence transfer exceeded advertised size' }
        $writer.Write($bytes, 0, $bytes.Length)
    }
    if (!$ended -or !$name -or $received -ne $expected) {
        throw "Evidence transfer incomplete: $received / $expected bytes"
    }
    $writer.Flush($true)
    $writer.Dispose()
    $writer = $null
    $actual = (Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $sha) { throw 'Evidence checksum mismatch' }
    $destination = Join-Path $destinationDir $name
    if (Test-Path -LiteralPath $destination) { throw 'Evidence file already exists in the project' }
    Move-Item -LiteralPath $part -Destination $destination
    $complete = $true
    [pscustomobject]@{ File = $destination; Bytes = $received; Sha256 = $actual }
}
finally {
    if ($writer) { $writer.Dispose() }
    $port.Dispose()
    if (!$complete -and $part -and (Test-Path -LiteralPath $part)) {
        Remove-Item -LiteralPath $part
    }
}
