[CmdletBinding()]
param([ValidateSet('Start','Stop','Status','Sensors','Summary')][string]$Action='Status')
$ErrorActionPreference='Stop'
$root=Join-Path $PSScriptRoot '05-monitor'
$previousTemp=$env:TEMP
$previousTmp=$env:TMP
try {
if ($Action -in 'Sensors','Start') {
    $env:TEMP=Join-Path $root 'temp'
    $env:TMP=$env:TEMP
}
if ($Action -eq 'Sensors') {
    $exe=Join-Path $root 'HWiNFO\HWiNFO64.exe'
    if ((Get-FileHash $exe).Hash -ne '670A7F202EC2086B34E46E9C11D8A00643A44E2F6CFF314B13016828FC9EFB3F') { throw 'Unexpected HWiNFO binary' }
    if (!(Get-Process HWiNFO64 -ErrorAction SilentlyContinue)) { Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe) }
    exit 0
}
$python=(Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
& $python -B (Join-Path $PSScriptRoot 'scripts/hardware_monitor.py') $Action.ToLowerInvariant()
exit $LASTEXITCODE
} finally {
    $env:TEMP=$previousTemp
    $env:TMP=$previousTmp
}
