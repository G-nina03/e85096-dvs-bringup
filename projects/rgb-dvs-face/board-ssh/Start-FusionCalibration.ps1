param([switch]$UseExistingSnapshot)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = 'C:/Users/DESKTOP/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
$output = Join-Path $PSScriptRoot 'fusion-calibration.json'
$snapshot = Join-Path $PSScriptRoot 'fusion-snapshot.npz'
$env:PYTHONPATH = Join-Path $root 'OpenFace-3.0/.runtime'
$env:OMP_NUM_THREADS = '1'
$env:TMP = Join-Path $root 'logs'
$env:TEMP = $env:TMP
if (!$UseExistingSnapshot) {
    & (Join-Path $root 'OpenFace-3.0/Run-OpenFace-Sample.ps1') -Stop
    $portFree = $false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        $port = [IO.Ports.SerialPort]::new('COM5',115200)
        try { $port.Open(); $portFree=$true } catch { } finally { $port.Dispose() }
        if ($portFree) { break }
        Start-Sleep -Milliseconds 500
    }
    if (!$portFree) { throw 'COM5가 사용 중입니다. PuTTY를 닫은 뒤 다시 실행하세요.' }
    & (Join-Path $PSScriptRoot 'Get-FusionSnapshot.ps1') -Output $snapshot
}
$candidate = Join-Path $PSScriptRoot 'fusion-calibration-candidate.json'
if (Test-Path $candidate) { Remove-Item -LiteralPath $candidate }
& $python -B (Join-Path $PSScriptRoot 'calibrate-fusion.py') $snapshot --output $candidate
if ($LASTEXITCODE) { throw '보정 도구가 정상 종료되지 않았습니다.' }
if (!(Test-Path $candidate)) { Write-Output '저장 없이 종료했습니다. 보정은 아직 적용되지 않았습니다.'; return }
Move-Item -LiteralPath $candidate -Destination $output -Force
& (Join-Path $PSScriptRoot 'Send-StarArtifact.ps1') -Path $output
$remote = 'set -eu; test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c; install -m 600 ~/.e850-star/fusion-calibration.json ~/.e850-dual/fusion-calibration.json; echo FUSION_CALIBRATION_INSTALLED'
$command = 'd=/tmp/ondevice-ssh; timeout 20 "$d/loader" --library-path "$d" "$d/dbclient" -T -p 22 -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 ''' + $remote + ''' </dev/null'
$encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($command))
& (Join-Path $PSScriptRoot 'Invoke-Com5.ps1') -CommandBase64 $encoded
if ($LASTEXITCODE) { throw '보드 전송에 실패했습니다.' }
$stamp = Get-Date -Format yyyyMMdd-HHmmss
$log = Join-Path $root "logs/openface-fusion-$stamp.log"
$err = Join-Path $root "logs/openface-fusion-$stamp.stderr.log"
$arguments = @('-NoProfile','-ExecutionPolicy','Bypass','-File',
               (Join-Path $root 'OpenFace-3.0/Run-OpenFace-Sample.ps1'),
               '-Live','-Seconds','0','-Threads','2','-StarBackend','onnx','-DisplayStatus')
$process = Start-Process -FilePath (Get-Command pwsh).Source -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $log -RedirectStandardError $err -PassThru
Write-Output "보정 적용 및 OpenFace 재시작. PID $($process.Id), 로그 $log"
