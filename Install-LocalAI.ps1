[CmdletBinding()]
param(
    [ValidateSet('All', 'Agent', 'Image', 'Llama', 'OpenCode', 'ComfyUI', 'ImageModels')]
    [string]$Component = 'All'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 3.0
$root = $PSScriptRoot

function Get-VerifiedFile($Url, $RelativePath, $Sha256, $DownloadedName = '') {
    $target = Join-Path $root $RelativePath
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    $partial = "$target.part"
    $candidate = $target
    if (-not (Test-Path -LiteralPath $target -PathType Leaf)) {
        if (-not $DownloadedName) { $DownloadedName = Split-Path -Leaf $target }
        $inbox = Join-Path $root "downloaded/$DownloadedName"
        if (Test-Path -LiteralPath $inbox -PathType Leaf) {
            $candidate = $inbox
        } else {
            Write-Host "Downloading $RelativePath"
            & curl.exe --fail --location --show-error --progress-bar --retry 2 --connect-timeout 20 `
                --speed-time 45 --speed-limit 32768 --continue-at - --output $partial $Url
            if ($LASTEXITCODE -ne 0) { throw "Download failed ($LASTEXITCODE). Retry to resume, or save $DownloadedName in downloaded and rerun." }
            $candidate = $partial
        }
    }
    Write-Host "Checking SHA-256 for $RelativePath"
    if ((Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash -ne $Sha256) {
        throw "SHA-256 mismatch for $candidate. Move this file aside before downloading a fresh copy."
    }
    if ($candidate -ne $target) { Move-Item -LiteralPath $candidate -Destination $target }
    return $target
}

function Expand-Release($Archives, $RelativeDestination, $ExpectedFile, $ReleaseFolder = '') {
    $destination = Join-Path $root $RelativeDestination
    $stage = "$destination.installing.$([guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory -Path $stage | Out-Null
    foreach ($archive in $Archives) {
        if ($archive.EndsWith('.zip')) {
            Expand-Archive -LiteralPath $archive -DestinationPath $stage -Force
        } else {
            $sevenZip = Get-VerifiedFile 'https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe' `
                'scripts/tools/7zr.exe' 'e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc'
            & $sevenZip x $archive "-o$stage" -y -bd
            if ($LASTEXITCODE -ne 0) { throw "Extraction failed. Archive: $archive. Staging directory: $stage" }
        }
    }
    $payload = $stage
    if ($ReleaseFolder) { $payload = Join-Path $stage $ReleaseFolder }
    if (-not (Test-Path -LiteralPath (Join-Path $payload $ExpectedFile) -PathType Leaf)) {
        throw "Unexpected archive layout in $payload. Expected $ExpectedFile."
    }
    if (Test-Path -LiteralPath $destination) { throw "Move the incomplete existing directory aside before retrying: $destination" }
    Move-Item -LiteralPath $payload -Destination $destination
    if ($ReleaseFolder) { [IO.Directory]::Delete($stage) }
}

function Install-Llama {
    $llamaRelease = 'https://github.com/ggml-org/llama.cpp/releases/download/b12973'
    if (-not (Test-Path (Join-Path $root '01-local-llm/runtime/llama-server.exe'))) {
        $server = 'llama-b12973-bin-win-cuda-12.4-x64.zip'
        $cuda = 'cudart-llama-bin-win-cuda-12.4-x64.zip'
        $archives = @(
            Get-VerifiedFile "$llamaRelease/$server" "01-local-llm/downloads/$server" 'a66111df88e53aef4cfb17309be34b5f368b8a072168efbf8764b49a7dff7aa2'
            Get-VerifiedFile "$llamaRelease/$cuda" "01-local-llm/downloads/$cuda" '8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6'
        )
        Expand-Release $archives '01-local-llm/runtime' 'llama-server.exe'
    } else { Write-Host 'Using the existing llama.cpp runtime.' }
    $name = 'Qwen3.8-27B-Q4_K_M.gguf'
    Get-VerifiedFile "https://huggingface.co/ggml-org/Qwen3.8-27B-GGUF/resolve/main/$name" `
        "01-local-llm/models/$name" '53c76c79094c8f908c185c12a7b341454be014f18bf43f140c4589890657c8cb' | Out-Null
}

function Install-OpenCode {
    if (Test-Path (Join-Path $root '02-opencode/runtime/opencode.exe')) {
        Write-Host 'Using the existing OpenCode runtime.'
        return
    }
    $archive = Get-VerifiedFile 'https://github.com/anomalyco/opencode/releases/download/v2.5.1/opencode-windows-x64.zip' `
        '02-opencode/downloads/opencode-v2.5.1-windows-x64.zip' '0072544b2a8bc9c8abbd866c7989bf41e70e8ff003b077acec8edbe63e7fe430' 'opencode-windows-x64.zip'
    Expand-Release @($archive) '02-opencode/runtime' 'opencode.exe'
}

function Install-ComfyUI {
    if (Test-Path (Join-Path $root '03-comfyui/runtime/ComfyUI/main.py')) {
        Write-Host 'Using the existing ComfyUI runtime.'
        return
    }
    $archive = Get-VerifiedFile 'https://github.com/Comfy-Org/ComfyUI/releases/download/v0.48.0/ComfyUI_windows_portable_nvidia.7z' `
        '03-comfyui/downloads/ComfyUI-v0.48.0-windows-nvidia.7z' '66356e4e1bf2271f1198c52c6b4260ed6efbc7b606c951aac53df21ab41d3d08' 'ComfyUI_windows_portable_nvidia.7z'
    Expand-Release @($archive) '03-comfyui/runtime' 'ComfyUI/main.py' 'ComfyUI_windows_portable'
}

function Install-ImageModels {
    $source = 'https://huggingface.co/Comfy-Org/Z-Image-Turbo/resolve/main/split_files'
    $target = '03-comfyui/models'
    Get-VerifiedFile "$source/diffusion_models/z_image_turbo_bf16.safetensors" `
        "$target/diffusion_models/z_image_turbo_bf16.safetensors" '2407613050b809ffdff18a4ac99af83ea6b95443ecebdf80e064a79c825574a6' | Out-Null
    Get-VerifiedFile "$source/text_encoders/qwen_3_4b.safetensors" `
        "$target/text_encoders/qwen_3_4b.safetensors" '6c671498573ac2f7a5501502ccce8d2b08ea6ca2f661c458e708f36b36edfc5a' | Out-Null
    Get-VerifiedFile "$source/vae/ae.safetensors" `
        "$target/vae/ae.safetensors" 'afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38' | Out-Null
}

# Serialize installs to prevent two curl processes writing the same partial file.
$lock = [IO.File]::Open((Join-Path $root 'install.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
$previousTemp = $env:TEMP
$previousTmp = $env:TMP
try {
    $env:TEMP = Join-Path $root '.local-ai/setup-temp'
    $env:TMP = $env:TEMP
    New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
    if ($Component -in 'All', 'Agent', 'OpenCode') { Install-OpenCode }
    if ($Component -in 'All', 'Agent', 'Llama') { Install-Llama }
    if ($Component -in 'All', 'Image', 'ComfyUI') { Install-ComfyUI }
    if ($Component -in 'All', 'Image', 'ImageModels') { Install-ImageModels }
} finally {
    $env:TEMP = $previousTemp
    $env:TMP = $previousTmp
    $lock.Dispose()
}
