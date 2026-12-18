param([ValidateSet('Palit77','Palit94','Solo64','SoloSpec','DualDraft8','DualDraft12','DualDraft16')][string]$GPUProfile='Palit77',[switch]$Mem100=$true,[switch]$Status,[switch]$Resume,[switch]$Preview,[double]$Hours=2,
      [switch]$Watch,[ValidateRange(1,3600)][int]$Seconds=5)
$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
if ($Watch) {
    if ($Resume -or $Preview) { throw 'Watch is read-only' }
    while ($true) {
        Clear-Host
        Write-Host ("Thermolog | {0:HH:mm:ss} | {1}s | Ctrl+C to exit" -f (Get-Date),$Seconds)
        try { & $PSCommandPath -Status | Out-Host }
        catch { Write-Warning $_.Exception.Message }
        Start-Sleep -Seconds $Seconds
    }
}
if ($Status) {
    $project=Join-Path $PSScriptRoot 'projects\thermolog-cpp'
    $job=Get-ChildItem 04-autonomy -Filter 'latest-*.json' | ForEach-Object {
        Get-Content $_.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
    } | Where-Object { $_.config.project -eq $project -and $_.config.build -eq 'cmake' } | Select-Object -First 1
    if (!$job) { Write-Output 'No Thermolog run yet'; return }
    $dir=Join-Path $PSScriptRoot ('04-autonomy\'+$job.name)
    Write-Output $dir
    $report=Get-Content (Join-Path $dir 'report.md') -Encoding UTF8
    $report | Select-Object -First 4
    $s=Get-Content .local-ai/status.json -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($s.mode -eq 'agent' -and $s.log) {
        Write-Output ("Server: "+$s.phase+" "+$s.dual+" "+$s.error)
        $csv=[IO.Path]::ChangeExtension($s.log,'csv')
        if (Test-Path $csv) {
            $head=Get-Content $csv -First 1
            $tail=Get-Content $csv -Tail 1
            $r=@($head,$tail) | ConvertFrom-Csv
            Write-Output "Sensors: $($r.time) | CPU $($r.cpu_C) C"
            foreach ($gpu in '3090','5060') {
                Write-Output ("RTX {0} | core {1} C | hot {2} C | mem {3} C | {4} W | {5} MiB" -f $gpu,$r."${gpu}_core",$r."${gpu}_hot",$r."${gpu}_mem",$r."${gpu}_W",$r."${gpu}_MiB")
            }
            if ($r.warning) { Write-Output "Warning: $($r.warning)" }
            if ($r.stop) { Write-Output "STOP: $($r.stop)" }
        }
        $speed='Waiting for token timings'
        $contextInfo=''
        $draftInfo=''
        if (Test-Path $s.log) {
            foreach ($line in (Get-Content $s.log -Tail 600)) {
                if ($line -match 'new prompt, .*task\.n_tokens = (\d+)') {
                    $contextInfo="Input: $($Matches[1]) / $($s.context) tokens"
                }
                if ($line -match 'task (\d+) \| draft acceptance = [\d.]+ \(\s*(\d+) accepted /\s*(\d+) generated' -and [int]$Matches[3] -gt 0) {
                    $draftInfo="Last draft (request $($Matches[1])): $($Matches[2])/$($Matches[3]) accepted ($([math]::Round(100.0*[int]$Matches[2]/[int]$Matches[3],1))%)"
                }
                if ($line -match 'task (\d+) \| processing task') { $speed="Request $($Matches[1]) | waiting for tokens" }
                if ($line -match 'task (\d+) \| n_gen =\s*(\d+), tg =\s*([\d.]+) t/s, tg_3s =\s*([\d.]+)') {
                    $speed="Request $($Matches[1]) | $($Matches[2]) tokens | avg $($Matches[3]) tok/s | 3s $($Matches[4]) tok/s"
                }
                if ($line -match 'stop processing:' -and $speed -notlike 'Idle*') { $speed='Idle | last sample: '+$speed }
            }
        }
        Write-Output $speed
        if ($contextInfo) { Write-Output $contextInfo }
        if ($draftInfo) { Write-Output $draftInfo }
    }
    $report | Select-Object -Skip 4 | Select-Object -Last 5
    return
}
$savedSettings=@{}
foreach ($key in 'LOCAL_INF_POST_SERVICE_332W','LOCAL_INF_UV_CHECK','LOCAL_INF_PALIT105') {
    $savedSettings[$key]=[Environment]::GetEnvironmentVariable($key)
}
try {
    $env:LOCAL_INF_POST_SERVICE_332W='0'
    $env:LOCAL_INF_UV_CHECK='1'
    if ($PSBoundParameters.ContainsKey('Mem100')) { Write-Warning 'Mem100 is obsolete. All guarded profiles use RTX 3090 VRAM >=100 C for more than 10 seconds.' }
    $env:LOCAL_INF_PALIT105='1'
    & "$PSScriptRoot\LocalAI.ps1" Auto -Project projects/thermolog-cpp -Build CMake -GPUProfile $GPUProfile -Hours $Hours -Resume:$Resume -Preview:$Preview
    $resultCode=$LASTEXITCODE
} finally {
    foreach ($key in $savedSettings.Keys) {
        [Environment]::SetEnvironmentVariable($key,$savedSettings[$key])
    }
}
exit $resultCode
