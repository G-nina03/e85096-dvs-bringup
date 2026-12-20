param([Parameter(Mandatory)][ValidateSet('Save','Verify','Restore','Check')][string]$Action)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$backup = Join-Path $project 'backup'
$sealedFile = Join-Path $backup 'e850-com5.dpapi'
if ((Get-Item $backup).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected backup link' }
$port = [IO.Ports.SerialPort]::new('COM5',115200)
$port.DtrEnable = $true
$port.ReadTimeout = 30000
$port.WriteTimeout = 20000
$port.NewLine = "`n"

function Wait-BoardReply([string]$pattern) {
    for ($i = 0; $i -lt 90; $i++) {
        $reply = $port.ReadLine().Trim()
        if ($reply -match $pattern) {return $reply}
        if ($reply -match '^RECOVERY_ERROR|^RESTORE_ERROR$') {throw "Board operation failed: $reply"}
    }
    throw 'Unexpected reply from COM5'
}

function Send-BoardFile([string]$name, [string]$digest) {
    $bytes = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot $name))
    $hash = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
    if ($digest -and $hash -ne $digest) {throw "Checksum error: $name"}
    $cmd='(umask 077; cd /tmp/ondevice-ssh || exit 1; t=$(stty -g) && stty raw -echo || exit 1; printf "\nFILE_READY\n"; timeout 45 head -c SIZE > NAME.part; stty "$t"; echo "HASH  NAME.part" | sha256sum -c - && mv NAME.part NAME) && echo FILE_OK || echo RESTORE_ERROR'
    $port.Write($cmd.Replace('SIZE',[string]$bytes.Length).Replace('HASH',$hash).Replace('NAME',$name)+"`r")
    $null = Wait-BoardReply '^FILE_READY$'
    for ($i=0; $i -lt $bytes.Length; $i+=16384) {
        $port.Write($bytes,$i,[Math]::Min(16384,$bytes.Length-$i))
    }
    $null = Wait-BoardReply '^FILE_OK$'
}

function Invoke-BoardRecovery([string]$mode) {
    $cmd='(t=$(stty -g) && stty raw -echo || exit 1; printf "\n"; timeout 25 /opt/e850-hdmi-runtime/python-arm64.sh -B /tmp/ondevice-ssh/board-recovery.py MODE; rc=$?; stty "$t"; exit "$rc") && echo RECOVERY_OK || echo RESTORE_ERROR'
    $port.Write($cmd.Replace('MODE',$mode)+"`r")
    $null = Wait-BoardReply '^READY_SECURE$'
    $port.WriteLine([Convert]::ToBase64String($key))
    if ($mode -eq 'save') {
        $line = Wait-BoardReply '^SEALED [A-Za-z0-9+/=]+$'
        $script:sealed = [Convert]::FromBase64String($line.Substring(7))
    } else {
        $port.WriteLine([Convert]::ToBase64String($sealed))
    }
    $null = Wait-BoardReply '^RECOVERY_OK$'
}

try {
    if ($Action -eq 'Save' -and (Test-Path $sealedFile)) {throw 'Existing recovery file will not be replaced.'}
    $scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
    $port.Open()
    $port.Write("`r")
    Start-Sleep -Milliseconds 500
    if ($port.ReadExisting() -notmatch '/ #') {throw 'COM5 shell unavailable'}
    $port.Write('test "$(uname -r)" = 5.10.157 && echo "87e913b141798791ffac0768cc047a2121e1f54a8ba1c1c95185df0c288e5aeb  /sys/class/block/mmcblk0/device/cid" | sha256sum -c - && test ! -L /tmp/ondevice-ssh && mkdir -p /tmp/ondevice-ssh && chmod 700 /tmp/ondevice-ssh && echo TARGET_OK || echo RESTORE_ERROR'+"`r")
    $null = Wait-BoardReply '^TARGET_OK$'
    Send-BoardFile 'board-recovery.py' ''
    if ($Action -eq 'Check' -or $Action -eq 'Save') {
        $key = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
        Invoke-BoardRecovery 'save'
        Invoke-BoardRecovery 'verify'
        if ($Action -eq 'Check') {Write-Host 'On-board sealing and verification OK'; return}
        $inputBytes = [byte[]]($key + $sealed)
        $encrypted = [Security.Cryptography.ProtectedData]::Protect($inputBytes,$null,$scope)
        $stream = [IO.File]::Open($sealedFile,'CreateNew','Write','None')
        try { $stream.Write($encrypted,0,$encrypted.Length); $stream.Flush($true) } finally { $stream.Dispose() }
        [Array]::Clear($inputBytes,0,$inputBytes.Length)
        [Array]::Clear($key,0,$key.Length)
    }
    $inputBytes = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($sealedFile),$null,$scope)
    $key = [byte[]]$inputBytes[0..31]
    $sealed = [byte[]]$inputBytes[32..($inputBytes.Length-1)]
    if ($Action -eq 'Restore') {
        Send-BoardFile 'runtime.tar.gz' '0abd743d3ebfde69b8f9223a2d24a0060159aa3aece4c7a13612d935f0061ca7'
        $port.Write('(cd /tmp/ondevice-ssh && tar -xzf runtime.tar.gz && chmod 700 loader && ./loader --library-path . ./dbclient -V) && echo SSH_READY || echo RESTORE_ERROR'+"`r")
        $null = Wait-BoardReply '^SSH_READY$'
        Invoke-BoardRecovery 'restore'
    }
    Invoke-BoardRecovery 'verify'
    Write-Host 'COM5 credentials match the Windows-protected recovery file.'
    if ($Action -eq 'Restore') {
        Send-BoardFile 'test-dvs.sh' ''
        Send-BoardFile 'start-dual-hdmi.sh' ''
        Send-BoardFile 'dual-hdmi.py' ''
        Send-BoardFile 'ov-stream.py' ''
        Send-BoardFile 'libturbojpeg.so.0' 'a953fad5cc022e6d728084973371401cdb6e74cce66d8c334d5caf8842ba3468'
        Send-BoardFile 'is-cis-ov5647-roi.ko' ''
        Send-BoardFile 'load-roi-driver.sh' ''
        Send-BoardFile 'ov-roi-control.py' ''
        if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'ov-roi.json')) {
            Send-BoardFile 'ov-roi.json' ''
        }
        Send-BoardFile 'face-com5.sh' ''
        Send-BoardFile 'restore-comsys.sh' ''
        $port.ReadTimeout = 70000
        $port.Write('sh /tmp/ondevice-ssh/restore-comsys.sh && echo WIFI_READY || echo RESTORE_ERROR'+"`r")
        $null = Wait-BoardReply '^WIFI_READY$'
        Write-Host 'comsys5G is connected with an IPv4 address.'
        $port.Write('d=/tmp/ondevice-ssh; timeout 25 "$d/loader" --library-path "$d" "$d/dbclient" -T -i "$d/ina_ed25519" -l ina fe80::200:fff:fe08:f54c%wlan0 ''test "$(id -un)" = ina && test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c'' </dev/null && echo DEBIAN_OK || echo RESTORE_ERROR'+"`r")
        $null = Wait-BoardReply '^DEBIAN_OK$'
        Write-Host 'SSH login to the Debian board via wlan0 verified.'
        Write-Host 'For a 12-second DVS test, run in the COM5 shell: sh /tmp/ondevice-ssh/test-dvs.sh'
        Write-Host 'For a split HDMI preview, run in the COM5 shell: sh /tmp/ondevice-ssh/start-dual-hdmi.sh'
    }
} finally {
    if ($key) { [Array]::Clear($key,0,$key.Length) }
    if ($inputBytes) { [Array]::Clear($inputBytes,0,$inputBytes.Length) }
    $port.Dispose()
}
