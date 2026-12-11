$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$ProjectRoot = $PSScriptRoot
$Python = $null

foreach ($Candidate in @(
    "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe",
    "$env:SystemDrive\Python314\python.exe",
    "$env:SystemDrive\Python313\python.exe",
    "$env:SystemDrive\Python312\python.exe",
    "$env:SystemDrive\Python311\python.exe",
    "$env:SystemDrive\Python310\python.exe"
)) {
    if (Test-Path -LiteralPath $Candidate) {
        $Python = $Candidate
        break
    }
}

if (-not $Python) {
    throw "Python 3.10 or later was not found."
}

Write-Output "[INFO] Python: $Python"
& $Python -m pip install --disable-pip-version-check --upgrade "pyinstaller>=6.0,<7.0"
& $Python -m pip install --disable-pip-version-check "Pillow>=10,<13"
if ($LASTEXITCODE -ne 0) { throw "Comparison viewer dependency installation failed." }

Push-Location $ProjectRoot
try {
    & $Python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --windowed `
        --name "VideoUpscaler" `
        --manifest "VideoUpscaler.manifest" `
        --copy-metadata "Pillow" `
        --add-data "docs/USER_MANUAL_KO.pdf;docs" `
        --add-data "setup_video_ai_engines.ps1;." `
        --add-data "setup_precision.ps1;." `
        --add-data "precision_upscale.py;." `
        --add-data "precision_stream.py;." `
        --add-data "gpu_clean.py;." `
        --add-data "setup_comparison_player.ps1;." `
        --add-data "comparison_pointer.lua;." `
        --add-data "comparison_gpu.glsl;." `
        "video_upscaler_gui.py"

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }

    $Exe = Join-Path $ProjectRoot "dist\VideoUpscaler.exe"
    if (-not (Test-Path -LiteralPath $Exe)) {
        throw "EXE was not generated: $Exe"
    }
    $PillowLicense = Join-Path $ProjectRoot "dist\licenses\Pillow-LICENSE.txt"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $PillowLicense) | Out-Null
    & $Python -c "import sys, shutil; from importlib.metadata import distribution; d=distribution('Pillow'); p=next(p for p in d.files if str(p).endswith('LICENSE')); shutil.copyfile(d.locate_file(p),sys.argv[1])" $PillowLicense
    if ($LASTEXITCODE -ne 0) { throw "Pillow license copy failed." }

    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $ProjectRoot 'build_cli.ps1') -Python $Python
    if ($LASTEXITCODE -ne 0) { throw 'CLI/MCP EXE build failed.' }

    $SizeMB = [math]::Round((Get-Item -LiteralPath $Exe).Length / 1MB, 1)
    Write-Output "[DONE] $Exe ($SizeMB MB)"
}
finally {
    Pop-Location
}

