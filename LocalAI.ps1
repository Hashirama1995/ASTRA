[CmdletBinding()]
param(
    [Parameter(Position=0)]
    [ValidateSet('Auto','Agent', 'Run', 'Image', 'Stop', 'Status', 'AgentPaths', 'CheckAgent', 'CheckImage')]
    [string]$Action = 'Status',
    [ValidateSet(8192, 32768, 65536)] [int]$Context = 32768,
    [string]$Project,
    [string]$GPUProfile,
    [string]$Prompt,
    [switch]$ServeOnly,
    [switch]$Switch,
    [switch]$LowVram,
    [switch]$Direct,
    [switch]$KV8,
    [ValidateSet('Auto','Developer','Writer','Researcher','Reviewer','Automation')]
    [string]$Profile = 'Auto',
    [ValidateRange(0.01,168)][double]$Hours = 2,
    [ValidateRange(1,10000)][int]$Steps = 10000,
    [switch]$Resume,
    [ValidateSet('Python','Cpp','CMake')][string]$Build,
    [switch]$Preview
)

$ErrorActionPreference = 'Stop'
if ($GPUProfile -and ($Action -ne 'Auto' -or $Build -ne 'CMake')) { throw 'GPUProfile requires Auto -Build CMake' }
if ($Build -and $Action -ne 'Auto') { throw '-Build requires Auto.' }
if ($Action -eq 'Run' -and [string]::IsNullOrWhiteSpace($Prompt)) { throw 'Run requires -Prompt.' }
if ($Prompt -and $Action -ne 'Run') { throw '-Prompt is only valid for Run.' }
$python = Join-Path $PSScriptRoot 'scripts/tools/python/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $command = Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
    $python = $command.Source
}
if ($Action -eq 'Auto') {
    if (!$Project -or $Switch -or $LowVram -or $ServeOnly) { throw 'Auto requires -Project and manages its own server.' }
    $argsAuto = @('-B', (Join-Path $PSScriptRoot 'scripts/task_manager.py'), '--project', $Project,
        '--context', $Context, '--hours', $Hours.ToString([cultureinfo]::InvariantCulture), '--steps', $Steps, '--profile', $Profile.ToLowerInvariant())
    if ($Resume) { $argsAuto += '--resume' }
    if ($GPUProfile) { $argsAuto += @('--gpu-profile',$GPUProfile) }
    if ($Build) { $argsAuto += @('--build',$Build.ToLowerInvariant()) }
    if ($Preview) { $argsAuto += '--preview' }
    if ($Direct) { $argsAuto += '--direct' }
    if ($KV8) { $argsAuto += '--kv8' }
    & $python @argsAuto
    exit $LASTEXITCODE
}
if ($Action -in 'CheckAgent','CheckImage') {
    $checkScript = if ($Action -eq 'CheckAgent') { 'check_agent.py' } else { 'check_image.py' }
    & $python -B (Join-Path $PSScriptRoot "scripts/$checkScript")
    exit $LASTEXITCODE
}
$arguments = @('-B', (Join-Path $PSScriptRoot 'scripts/local_ai.py'), $Action.ToLowerInvariant(), '--context', $Context)
if ($Project) { $arguments += @('--project', $Project) }
if ($ServeOnly) { $arguments += '--serve-only' }
if ($Switch) { $arguments += '--switch' }
if ($LowVram) { $arguments += '--lowvram' }
if ($Direct) { $arguments += '--direct' }
if ($KV8) { $arguments += '--kv8' }
if ($Prompt) {
    # Pass arbitrary text via stdin. Windows PowerShell munges embedded quotes in native arguments.
    $previousEncoding = $OutputEncoding
    try {
        $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        $Prompt | & $python @arguments
        exit $LASTEXITCODE
    } finally { $OutputEncoding = $previousEncoding }
}
& $python @arguments
exit $LASTEXITCODE
