param(
    [ValidateRange(0,1918)][int]$X=320,
    [ValidateRange(0,1078)][int]$Y=120,
    [ValidateRange(320,1920)][int]$Width=1280,
    [ValidateRange(240,1080)][int]$Height=960,
    [switch]$NoRestart
)
$ErrorActionPreference='Stop'
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if($X%2 -or $Y%2 -or $Width%32 -or $Height%2 -or $X+$Width -gt 1920 -or $Y+$Height -gt 1080){
    throw '1920x1080 안의 영역이어야 합니다. X/Y는 짝수, 너비는 32배수, 높이는 짝수여야 합니다.'
}
& (Join-Path $root 'OpenFace-3.0/Run-OpenFace-Sample.ps1') -Stop
$free=$false
for($n=0;$n -lt 40;$n++){
    $p=[IO.Ports.SerialPort]::new('COM5',115200)
    $p.DtrEnable=$true
    try{$p.Open();$free=$true}catch{}finally{$p.Dispose()}
    if($free){break}
    Start-Sleep -Milliseconds 250
}
if(!$free){throw 'COM5가 사용 중입니다. PuTTY를 닫고 다시 실행하세요.'}
$mode=if($NoRestart){''}else{' --restart'}
$command="/opt/e850-hdmi-runtime/python-arm64.sh -B /tmp/ondevice-ssh/ov-roi-control.py --roi $X,$Y,$Width,$Height$mode"
$encoded=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($command))
$output=& (Join-Path $root 'board-ssh/Invoke-Com5.ps1') -CommandBase64 $encoded -Seconds 100
$output | Write-Output
$line=($output -split "`n" | Where-Object{$_ -match '^ROI_CONFIGURED '}) | Select-Object -Last 1
if(!$line){throw 'ROI 적용 완료 응답이 없습니다. 위 보드 출력을 확인하세요.'}
$configuration=$line.Substring(15).Trim() | ConvertFrom-Json
$configuration | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'current-roi.json') -Encoding utf8
$configuration | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $root 'board-ssh/ov-roi.json') -Encoding utf8
if(!$NoRestart -and $configuration.restarted){
    $stamp=Get-Date -Format yyyyMMdd-HHmmss
    $log=Join-Path $root "logs/openface-roi-$stamp.log"
    $err=Join-Path $root "logs/openface-roi-$stamp.stderr.log"
    $arguments=@('-NoProfile','-ExecutionPolicy','Bypass','-File',
                 (Join-Path $root 'OpenFace-3.0/Run-OpenFace-Sample.ps1'),'-Live','-Seconds','0',
                 '-Threads','2','-StarBackend','onnx','-DisplayStatus')
    Start-Process -FilePath (Get-Command pwsh).Source -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $log -RedirectStandardError $err | Out-Null
    Write-Output "ROI 변경 및 OpenFace 재시작. 로그: $log"
}
