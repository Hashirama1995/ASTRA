param([ValidateSet("Enable","Disable","Status")][string]$Action="Status")
$ErrorActionPreference="Stop"
$key="HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$name="LocalInfPalit3090"
$command='"C:\Python314\pythonw.exe" -I -B "A:\local_inf\scripts\uv3090.py" startup'
$current=(Get-ItemProperty -LiteralPath $key).$name
if ($current -and $current -ne $command) { throw "Different autorun entry, no changes" }
if ($Action -eq "Enable") {
    New-ItemProperty -LiteralPath $key -Name $name -Value $command -PropertyType String -Force | Out-Null
}
if ($Action -eq "Disable" -and $current) { Remove-ItemProperty -LiteralPath $key -Name $name }
(Get-ItemProperty -LiteralPath $key).$name
