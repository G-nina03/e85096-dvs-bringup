param(
    [Parameter(Mandatory)][string]$CommandBase64,
    [ValidateRange(1,120)][int]$Seconds = 25
)
$ErrorActionPreference = 'Stop'
$command = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($CommandBase64))
if ($command.Contains("`n") -or $command.Length -gt 980) { throw 'Expected one short shell command' }
$port = [IO.Ports.SerialPort]::new('COM5',115200)
$port.DtrEnable = $true
$port.ReadBufferSize = 1048576
$port.WriteTimeout = 5000
try {
    $port.Open()
    $port.Write("`r")
    Start-Sleep -Milliseconds 400
    $initial = $port.ReadExisting()
    if ($initial -notmatch '/ #') { Write-Output $initial; throw 'COM5 shell prompt unavailable' }
    $port.Write($command + "; printf '\\nE850_DONE_%s\\n' `"`$?`"".Replace('\\','\') + "`r")
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $result = ''
    while ($watch.Elapsed.TotalSeconds -lt $Seconds) {
        Start-Sleep -Milliseconds 150
        $result += $port.ReadExisting()
        if ($result -match '(?m)^E850_DONE_[0-9]+\r?$') { Write-Output $result; return }
    }
    Write-Output $result
    throw 'Timed out waiting for COM5 command completion'
} finally { $port.Dispose() }
