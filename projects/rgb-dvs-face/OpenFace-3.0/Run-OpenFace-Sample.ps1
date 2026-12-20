param(
    [string]$Image = (Join-Path $PSScriptRoot 'images\89.jpg'),
    [string]$Output = (Join-Path $PSScriptRoot 'results\sample-89'),
    [string]$Python = 'python',
    [switch]$Live,
    [switch]$Stop,
    [switch]$DisplayStatus,
    [switch]$FusionPipe,
    [ValidateRange(0,600)][int]$Seconds = 120,
    [ValidateSet('pipe','shell')][string]$Transport = 'pipe',
    [ValidateSet(1,2,4)][int]$Threads = 2,
    [ValidateSet('onnx','torch')][string]$StarBackend = 'onnx'
)

$ErrorActionPreference = 'Stop'
$stopFile = Join-Path (Split-Path -Parent $PSScriptRoot) 'logs\stop-openface-live'
if ($Stop) {
    $null = New-Item -ItemType File -Path $stopFile -Force
    Write-Output 'Requested OpenFace stop'
    return
}
if ($Live -and (Test-Path -LiteralPath $stopFile)) {
    Remove-Item -LiteralPath $stopFile
}
$runtime = Join-Path $PSScriptRoot '.runtime'
$extras = Join-Path $PSScriptRoot '.runtime-extra'
$pythonPath = "$runtime;$extras"
if ($Live -and $StarBackend -eq 'onnx') {
    $pythonPath += ';' + (Join-Path $PSScriptRoot '.star-runtime')
}
$cache = Join-Path $PSScriptRoot 'results\cache'
$null = New-Item -ItemType Directory -Path $cache -Force

$settings = @{
    PYTHONPATH = $pythonPath
    TMP = $cache
    TEMP = $cache
    MPLCONFIGDIR = $cache
    TORCH_HOME = $cache
    HF_HOME = $cache
    HF_HUB_OFFLINE = '1'
    OMP_NUM_THREADS = '1'
    MKL_NUM_THREADS = '1'
}
$previous = @{}
try {
    foreach ($setting in $settings.GetEnumerator()) {
        $previous[$setting.Key] = [Environment]::GetEnvironmentVariable($setting.Key, 'Process')
        [Environment]::SetEnvironmentVariable($setting.Key, $setting.Value, 'Process')
    }
    if ($Live) {
        $liveArgs = @('--seconds', $Seconds, '--transport', $Transport, '--threads', $Threads,
                      '--star-backend', $StarBackend)
        if ($DisplayStatus) { $liveArgs += '--display-status' }
        if ($FusionPipe) { $liveArgs += '--fusion-pipe' }
        & $Python -B -u (Join-Path $PSScriptRoot 'live_com5.py') @liveArgs
    } else {
        & $Python -B (Join-Path $PSScriptRoot 'reproduce_image.py') $Image $Output
    }
    if ($LASTEXITCODE) { throw "OpenFace exited with status $LASTEXITCODE" }
} finally {
    foreach ($setting in $previous.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($setting.Key, $setting.Value, 'Process')
    }
}
