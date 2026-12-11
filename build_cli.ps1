param([string]$Python = '')
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
if (-not $Python) {
    $Python = & py -3 -c 'import sys; print(sys.executable)'
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.10 or later was not found.' }
}
Push-Location $PSScriptRoot
try {
    & $Python -m PyInstaller --noconfirm --clean --onefile --console `
        --name 'VideoUpscalerCLI' --manifest 'VideoUpscaler.manifest' `
        --copy-metadata 'Pillow' `
        --add-data 'precision_upscale.py;.' `
        --add-data 'precision_stream.py;.' `
        --add-data 'gpu_clean.py;.' `
        'upscaler_cli.py'
    if ($LASTEXITCODE -ne 0) { throw 'CLI/MCP EXE build failed.' }
    Write-Output "[DONE] $PSScriptRoot\dist\VideoUpscalerCLI.exe"
}
finally { Pop-Location }
