[CmdletBinding()]
param(
    [ValidateSet('Preview','Check','Start','Resume','Status','Diagnose')]
    [Parameter(Position=0)][string]$Action='Preview',
    [ValidateRange(0.01,168)][double]$Hours=2,
    [ValidateRange(1,10000)][int]$Steps=10000,
    [ValidateSet('Original','Single','Baseline','DualGPU-64K','DualGPU-Quality','Q6')]
    [string]$GPUProfile
)
$ErrorActionPreference='Stop'
$project=Join-Path $PSScriptRoot 'projects/logbook-cpp'
$runner=Join-Path $PSScriptRoot 'LocalAI.ps1'
$python=Join-Path $PSScriptRoot 'scripts/tools/python/python.exe'
if (!(Test-Path -LiteralPath $python)) { $python=(Get-Command python.exe -CommandType Application | Select-Object -First 1).Source }
if ($Action -in 'Status','Diagnose') {
    $base=Join-Path $PSScriptRoot '04-autonomy'
    $latest=Get-ChildItem -LiteralPath $base -Filter 'latest-*.json' -File | ForEach-Object {
        Get-Content -LiteralPath $_.FullName -Encoding UTF8 -Raw | ConvertFrom-Json
    } | Where-Object { $_.config.project -eq $project.Replace('/','\') -and $_.config.build -eq 'cmake' } | Select-Object -First 1
    if (!$latest) { Write-Output 'No Logbook run yet.'; exit 0 }
    $folder=Join-Path $base $latest.name
    Write-Output $folder
    if ($Action -eq 'Diagnose') {
        & $python -B (Join-Path $PSScriptRoot 'scripts/trial_feedback.py') $folder
        exit $LASTEXITCODE
    }
    $progress=Join-Path $folder 'progress.json'
    if (Test-Path -LiteralPath $progress) {
        $state=Get-Content -LiteralPath $progress -Raw -Encoding UTF8 | ConvertFrom-Json
        Write-Output ("Last attempt: " + $state.current)
    }
    $report=Join-Path $folder 'report.md'
    if (Test-Path -LiteralPath $report) { Get-Content -LiteralPath $report -Encoding UTF8 }
    exit 0
}
if ($Action -eq 'Check') {
    & $python -B -m unittest discover -s (Join-Path $PSScriptRoot 'scripts') -p 'test_*.py' -v
    exit $LASTEXITCODE
}
& $runner Auto -Project $project -Build CMake -Context 32768 -GPUProfile $GPUProfile -Hours $Hours -Steps $Steps -Preview:($Action -eq 'Preview') -Resume:($Action -eq 'Resume')
exit $LASTEXITCODE
