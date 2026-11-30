$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
if ($env:VIDEO_UPSCALER_DATA_DIR) { $DataRoot = $env:VIDEO_UPSCALER_DATA_DIR }
elseif ((Join-Path $env:LOCALAPPDATA 'VideoUpscalerAI') -match '[^\x00-\x7F]') { $DataRoot = Join-Path $env:PUBLIC 'VideoUpscalerAI' }
else { $DataRoot = Join-Path $env:LOCALAPPDATA 'VideoUpscalerAI' }
$Destination = Join-Path $DataRoot 'tools\mpv'
if (Test-Path -LiteralPath (Join-Path $Destination 'mpv.exe')) { Write-Output '[READY] mpv GPU comparison player'; exit 0 }
$Headers = @{ 'User-Agent'='VideoUpscaler-Comparison-Installer' }
$Release = Invoke-RestMethod -Headers $Headers -Uri 'https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest'
$Asset = $Release.assets | Where-Object { $_.name -match '^mpv-x86_64-\d+-git-.+\.7z$' } | Select-Object -First 1
if (-not $Asset) { throw 'Officially linked mpv Windows build was not found.' }
$TemporaryRoot = Join-Path $env:TEMP ('VideoComparison-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $TemporaryRoot | Out-Null
try {
    $Archive = Join-Path $TemporaryRoot $Asset.name
    Write-Output ('[INFO] Downloading ' + $Asset.name)
    Invoke-WebRequest -Headers $Headers -Uri $Asset.browser_download_url -OutFile $Archive -UseBasicParsing
    $Extracted = Join-Path $TemporaryRoot 'unpacked'
    New-Item -ItemType Directory -Force -Path $Extracted | Out-Null
    & tar.exe -xf $Archive -C $Extracted
    if ($LASTEXITCODE -ne 0) { throw 'mpv archive extraction failed.' }
    $Player = Get-ChildItem -LiteralPath $Extracted -Filter 'mpv.exe' -File -Recurse | Select-Object -First 1
    if (-not $Player) { throw 'mpv.exe missing from archive.' }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    Copy-Item -Path (Join-Path $Player.Directory.FullName '*') -Destination $Destination -Recurse -Force
    $License = Join-Path $Destination 'COPYING.GPLv2'
    Invoke-WebRequest -Headers $Headers -Uri 'https://raw.githubusercontent.com/mpv-player/mpv/master/LICENSE.GPL' -OutFile $License -UseBasicParsing
    @("Build: $($Asset.browser_download_url)", "Build/source recipes: https://github.com/shinchiro/mpv-winbuild-cmake/tree/$($Release.tag_name)",
      'Player source: https://github.com/mpv-player/mpv', 'Included documentation: doc',
      'mpv/FFmpeg and dependencies retain their respective licenses. See archive documentation.') |
        Set-Content -LiteralPath (Join-Path $Destination 'BUILD_SOURCE.txt') -Encoding UTF8
    Write-Output ('[DONE] ' + $Destination)
}
finally {
    $ResolvedTemporary = [IO.Path]::GetFullPath($TemporaryRoot)
    $AllowedTemporary = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
    if (-not $ResolvedTemporary.StartsWith($AllowedTemporary,[StringComparison]::OrdinalIgnoreCase)) { throw 'Unsafe temporary path.' }
    Remove-Item -LiteralPath $ResolvedTemporary -Recurse -Force
}
