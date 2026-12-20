param([Parameter(Mandatory)][ValidatePattern('^\u3147$')][string]$GoSignal,[Parameter(Mandatory)][ValidateSet('eyes','mouth','nose','quiet')][string]$Phase,[ValidateRange(0,10)][int]$Seconds=8)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$folder=Join-Path $root 'calibration\priority-live-20261220'
$null=New-Item -ItemType Directory -Path $folder -Force
$source=Join-Path $PSScriptRoot 'live-fusion-pair.npz'
$before=if(Test-Path -LiteralPath $source){(Get-Item -LiteralPath $source).LastWriteTimeUtc.Ticks}else{0}
$started=[DateTimeOffset]::UtcNow.ToString('o')
if($Seconds){Start-Sleep -Seconds $Seconds}
$null=New-Item -ItemType File -Path (Join-Path $root 'logs\request-fusion-snapshot') -Force
$watch=[Diagnostics.Stopwatch]::StartNew()
while($watch.Elapsed.TotalSeconds -lt 10){
    if((Test-Path -LiteralPath $source) -and (Get-Item -LiteralPath $source).LastWriteTimeUtc.Ticks -gt $before){
        $target=Join-Path $folder ($Phase+'-'+(Get-Date -Format 'HHmmss')+'.npz')
        Copy-Item -LiteralPath $source -Destination $target
        @{phase=$Phase;started_utc=$started;duration_requested_s=$Seconds;received_utc=[DateTimeOffset]::UtcNow.ToString('o');file=$target}|ConvertTo-Json -Compress|Add-Content -LiteralPath (Join-Path $folder 'phases.jsonl')
        Write-Output "Saved $Phase";return
    }
    Start-Sleep -Milliseconds 100
}
throw 'No new snapshot received; phase was not saved'

