param(
    [Parameter(Mandatory)][string]$Path,
    [switch]$KeepOnCom5Board,
    [switch]$LocalOnly
)

$ErrorActionPreference = 'Stop'
if ($LocalOnly -and !$KeepOnCom5Board) { throw 'LocalOnly requires an explicitly retained project program' }
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$file = Get-Item -LiteralPath $Path
if (!$file.FullName.StartsWith("$root\", [StringComparison]::OrdinalIgnoreCase) -or
    $file.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint) -or
    $file.Name -notmatch '^[a-zA-Z0-9_.-]+$' -or $file.Length -gt 104857600 -or $file.Length -eq 0) {
    throw 'Expected one regular benchmark file inside the project (up to 100 MiB)'
}
$sha = (Get-FileHash -LiteralPath $file.FullName).Hash.ToLowerInvariant()
if ($KeepOnCom5Board -and $file.Name -notin @('ov-stream.py','dual-hdmi.py','start-dual-hdmi.sh','face-com5.sh','libturbojpeg.so.0','onboard-runtime.tar.gz','onboard-cpu.tar.gz','ov-onboard.py','onboard-models.py','start-onboard.sh')) {
    throw 'Only the named project camera/display/inference artifacts may be retained on the COM5 board'
}
$port = [IO.Ports.SerialPort]::new('COM5',115200)
$port.DtrEnable = $true
$port.ReadTimeout = 230000
$port.WriteTimeout = 15000
$source = [IO.File]::OpenRead($file.FullName)

function Wait-StarMarker([string]$marker) {
    $recent = [Collections.Generic.List[string]]::new()
    for ($i = 0; $i -lt 40; $i++) {
        $line = $port.ReadLine().Trim()
        if ($line -eq $marker) { return }
        if ($recent.Count -ge 6) { $recent.RemoveAt(0) }
        $recent.Add($line)
        if ($line -eq 'STAR_SEND_FAILED') {
            # A long command can wrap its echoed "|| echo STAR_SEND_FAILED"
            # across two terminal lines before the command actually runs.
            if ($recent.Count -ge 2 -and $recent[$recent.Count-2] -match '\|\| echo\s*$') {
                continue
            }
            throw "Board reported a transfer error while waiting for $marker. Recent: $($recent -join ' | ')"
        }
    }
    throw "Did not receive $marker. Recent: $($recent -join ' | ')"
}

try {
    $port.Open()
    $port.Write("`r")
    Start-Sleep -Milliseconds 450
    if ($port.ReadExisting() -notmatch '/ #') { throw 'Expected the COM5 BusyBox prompt' }
    $receive = '(umask 077; d=/tmp/ondevice-ssh; cd "$d" || exit; t=$(stty -g) || exit; trap ''stty "$t"'' EXIT; stty raw -echo || exit; printf "\nSTAR_READY\n"; timeout 200 head -c SIZE > star-xfer.part; stty "$t"; echo "SHA  star-xfer.part" | sha256sum -c -) && echo STAR_RAM_OK || echo STAR_SEND_FAILED'
    $port.Write($receive.Replace('SIZE',[string]$file.Length).Replace('SHA',$sha) + "`r")
    Wait-StarMarker 'STAR_READY'
    $buffer = [byte[]]::new(65536)
    while (($length = $source.Read($buffer,0,$buffer.Length)) -gt 0) {
        $port.Write($buffer,0,$length)
    }
    Wait-StarMarker 'STAR_RAM_OK'
    if ($KeepOnCom5Board) {
        $port.Write('cp /tmp/ondevice-ssh/star-xfer.part /tmp/ondevice-ssh/' + $file.Name + ' && echo STAR_LOCAL_OK || echo STAR_SEND_FAILED' + "`r")
        Wait-StarMarker 'STAR_LOCAL_OK'
    }
    if ($LocalOnly) {
        [pscustomobject]@{ File = $file.Name; Bytes = $file.Length; Sha256 = $sha; Target = 'COM5 board only' }
        return
    }
    $send = 'd=/tmp/ondevice-ssh; timeout 180 "$d/loader" --library-path "$d" "$d/dbclient" -T -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 ''set -eu; test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c; umask 077; mkdir -p ~/.e850-star; cd ~/.e850-star; cat > NAME.part; echo "SHA  NAME.part" | sha256sum -c -; mv NAME.part NAME'' < "$d/star-xfer.part" && rm -f "$d/star-xfer.part" && echo STAR_DEBIAN_OK || echo STAR_SEND_FAILED'
    $port.Write($send.Replace('NAME',$file.Name).Replace('SHA',$sha) + "`r")
    Wait-StarMarker 'STAR_DEBIAN_OK'
    [pscustomobject]@{ File = $file.Name; Bytes = $file.Length; Sha256 = $sha }
} finally {
    $source.Dispose()
    $port.Dispose()
}
