param([switch]$Keep, [string]$CommandBase64)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$credential = Import-Clixml -LiteralPath (Join-Path $project '.secrets\debian-ina.credential.xml')
$port = [IO.Ports.SerialPort]::new('COM5',115200)
$port.DtrEnable = $true
$port.WriteTimeout = 5000
$clock = [Diagnostics.Stopwatch]::StartNew()
try {
    while (!$port.IsOpen) {
        try { $port.Open() } catch {
            if ($clock.Elapsed.TotalSeconds -gt 15) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
    $port.Write("`r")
    Start-Sleep -Milliseconds 400
    if ($port.ReadExisting() -notmatch '/ #') {
        # Release an incomplete previous startup/authentication conversation.
        $port.Write([string][char]3)
        Start-Sleep -Milliseconds 400
        $port.Write("`r")
        Start-Sleep -Milliseconds 400
        if ($port.ReadExisting() -notmatch '/ #') { throw 'COM5 BusyBox prompt unavailable' }
    }
    $mode = if ($Keep) { ' keep' } else { '' }
    $command = 'sh /tmp/ondevice-ssh/start-dual-hdmi.sh' + $mode
    if ($CommandBase64) {
        $command = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($CommandBase64))
        if ($command.Contains("`n") -or $command.Length -gt 980) { throw 'Expected one short COM5 project command' }
    }
    $port.Write($command + "; printf '\nDEMO_START_DONE_%s\n' `"`$?`"`r")
    $pending = ''
    $output = ''
    $auth = 0
    $clock.Restart()
    while ($clock.Elapsed.TotalSeconds -lt 100) {
        Start-Sleep -Milliseconds 100
        $chunk = $port.ReadExisting()
        $pending += $chunk
        $output += $chunk
        if ($pending -match '\[sudo\] password for ina:') {
            if (++$auth -gt 1) { throw 'Administrator authentication was rejected' }
            $port.Write($credential.GetNetworkCredential().Password + "`n")
            $pending = ''
        }
        if ($output -match '(?m)^DEMO_START_DONE_([0-9]+)\r?$') {
            if ($Matches[1] -ne '0') { throw ('HDMI start failed: ' + $output) }
            Write-Output $output
            return
        }
    }
    throw ('HDMI startup timed out: ' + $output)
} finally {
    $port.Dispose()
    $credential = $null
}
