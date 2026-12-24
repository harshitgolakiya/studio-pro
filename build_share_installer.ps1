param(
    [string]$SourceApp = (Join-Path $PSScriptRoot 'agency-build\dist\Shadow'),
    [string]$WorkRoot = (Join-Path $PSScriptRoot 'share-build'),
    [string]$ExecutableOverride = ''
)
$ErrorActionPreference = 'Stop'
$sourceRoot = [IO.Path]::GetFullPath($SourceApp)
$shareRoot = [IO.Path]::GetFullPath($WorkRoot)
$appRoot = Join-Path $shareRoot 'dist\Shadow'
if (-not (Test-Path -LiteralPath (Join-Path $sourceRoot 'Shadow.exe'))) {
    throw 'Build and verify the current full application first with Shadow.spec.'
}
if ($ExecutableOverride -and -not (Test-Path -LiteralPath $ExecutableOverride -PathType Leaf)) {
    throw 'The rebuilt executable was not found.'
}
if (Test-Path -LiteralPath $appRoot) { throw 'Choose a fresh WorkRoot; the staged app already exists.' }
$modelFolders = @('kokoro-v1', 'whisper-base.en', 'whisper-base', 'diarization', 'denoise', 'color', 'licenses')
$modelPrefix = '_internal\vendor\models\'
New-Item -ItemType Directory -Force -Path $appRoot | Out-Null
foreach ($file in Get-ChildItem -LiteralPath $sourceRoot -Recurse -File) {
    $relative = [IO.Path]::GetRelativePath($sourceRoot, $file.FullName)
    if ($relative.StartsWith($modelPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        $modelFolder = $relative.Substring($modelPrefix.Length).Split('\')[0]
        if ($modelFolder -notin $modelFolders) { continue }
    }
    $target = Join-Path $appRoot $relative
    New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($target)) | Out-Null
    if ($ExecutableOverride -and $relative -eq 'Shadow.exe') {
        Copy-Item -LiteralPath $ExecutableOverride -Destination $target
        continue
    }
    # Fast local staging without altering the verified full build. Cross-drive builds copy.
    try { New-Item -ItemType HardLink -Path $target -Target $file.FullName -ErrorAction Stop | Out-Null }
    catch { Copy-Item -LiteralPath $file.FullName -Destination $target }
}
$reportRoot = Join-Path $shareRoot 'verification'
New-Item -ItemType Directory -Force -Path $reportRoot | Out-Null
@{ source = $sourceRoot; app = $appRoot; executable_override = $ExecutableOverride; model_folders = $modelFolders;
   optional_models = 'Install additional languages and larger speech models in Models.' } |
    ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $reportRoot 'profile.json') -Encoding utf8
$compiler = @((Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
              'C:\Program Files (x86)\Inno Setup 6\ISCC.exe') |
    Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $compiler) { throw 'Inno Setup 6 was not found.' }
$installerRoot = Join-Path $shareRoot 'installer'
New-Item -ItemType Directory -Force -Path $installerRoot | Out-Null
& $compiler ('/DMyAppSource=' + $appRoot) '/DMyAppOutputName=Shadow-Setup' '/DMyAppUserInstall=1' `
    '/DMyAppDiskSpanning=no' '/DMyAppCompression=lzma2' '/DMyAppSolidCompression=yes' `
    ('/O' + $installerRoot) (Join-Path $PSScriptRoot 'installer.iss')
if ($LASTEXITCODE -ne 0) { throw 'Single-file installer compilation failed.' }
$installer = Join-Path $installerRoot 'Shadow-Setup.exe'
(Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant() + '  Shadow-Setup.exe' |
    Set-Content -LiteralPath (Join-Path $installerRoot 'SHA256SUMS.txt') -Encoding ascii
Write-Output "Single-file installer: $installer"
