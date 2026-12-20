param(
    [ValidateRange(4,40)][int]$Count = 16,
    [ValidateRange(1,20)][int]$IntervalSeconds = 3
)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$request = Join-Path $projectRoot 'logs/request-fusion-snapshot'
$incoming = Join-Path $projectRoot 'board-ssh/live-fusion-pair.npz'
$folder = Join-Path $PSScriptRoot ('capture-' + (Get-Date -Format yyyyMMdd-HHmmss))
$null = New-Item -ItemType Directory -Path $folder
$manifest = Join-Path $folder 'manifest.jsonl'
Write-Output "Saving $Count pairs to $folder"
Write-Output 'Keep both cameras fixed; move the flat target to varied positions and distances.'
Write-Output 'At each pose, add only a tiny motion so event dots do not smear.'
for ($index = 1; $index -le $Count; $index++) {
    $previous = if (Test-Path -LiteralPath $incoming) {
        (Get-Item -LiteralPath $incoming).LastWriteTimeUtc
    } else {
        [datetime]::MinValue
    }
    $null = New-Item -ItemType File -Path $request -Force
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        Start-Sleep -Milliseconds 100
        if ($timer.Elapsed.TotalSeconds -ge 35) {
            throw "Pair $index did not arrive. Earlier files remain in $folder."
        }
    } until ((Test-Path -LiteralPath $incoming) -and
             (Get-Item -LiteralPath $incoming).LastWriteTimeUtc -gt $previous)
    $name = 'pair-{0:D3}.npz' -f $index
    $path = Join-Path $folder $name
    Copy-Item -LiteralPath $incoming -Destination $path
    $entry = [ordered]@{
        pair = $name
        pc_time_utc = (Get-Date).ToUniversalTime().ToString('o')
        bytes = (Get-Item -LiteralPath $path).Length
        sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    Add-Content -LiteralPath $manifest -Value ($entry | ConvertTo-Json -Compress)
    Write-Output ("{0}/{1} {2} {3} bytes" -f $index,$Count,$name,$entry.bytes)
    if ($index -lt $Count) { Start-Sleep -Seconds $IntervalSeconds }
}
Write-Output "PAIR_CAPTURE_COMPLETE $folder"
