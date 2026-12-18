param(
    [ValidateSet('Solo64','SoloSpec','DualDraft8','DualDraft12','DualDraft16')][string]$GPUProfile='SoloSpec',
    [string]$Project,
    [switch]$Preview
)
$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
$py=Join-Path $PSScriptRoot 'scripts/tools/python/python.exe'
if (!(Test-Path -LiteralPath $py)) { $py=(Get-Command python.exe -CommandType Application | Select-Object -First 1).Source }
$action=if ($Preview) {'Preview'} else {'Agent'}
$params=@('-B','scripts/dual_gpu.py',$action,'--profile',$GPUProfile)
if ($Project) { $params+=@('--project',$Project) }
& $py @params
exit $LASTEXITCODE
