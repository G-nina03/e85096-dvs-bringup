param([Parameter(Mandatory)][ValidateSet('eyes-open','eyes-closed','eyes-reopened','mouth-open','mouth-closed')][string]$Phase)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$source=Join-Path $PSScriptRoot 'live-fusion-pair.npz'
$request=Join-Path $root 'logs\request-fusion-snapshot'
$before=if(Test-Path -LiteralPath $source){(Get-Item -LiteralPath $source).LastWriteTimeUtc.Ticks}else{0}
$start=[DateTimeOffset]::UtcNow.ToString('o')
New-Item -ItemType File -Path $request -Force|Out-Null
$watch=[Diagnostics.Stopwatch]::StartNew()
while($watch.Elapsed.TotalSeconds -lt 10){
    if((Test-Path -LiteralPath $source) -and (Get-Item -LiteralPath $source).LastWriteTimeUtc.Ticks -gt $before){
        $destination=Join-Path $root ('calibration\small-'+$Phase+'-20261220.npz')
        Copy-Item -LiteralPath $source -Destination $destination
        @{phase=$Phase;requested_utc=$start;received_utc=[DateTimeOffset]::UtcNow.ToString('o');file=$destination}|ConvertTo-Json -Compress|Add-Content -LiteralPath (Join-Path $root 'logs\small-motion-captures.jsonl')
        Write-Output "Saved $Phase"
        return
    }
    Start-Sleep -Milliseconds 100
}
throw "No new snapshot received for $Phase"
