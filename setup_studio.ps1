param(
    [string]$Python = "python",
    [switch]$SkipOffice,
    [switch]$SkipModels
)
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    & $Python -m pip install -r requirements-studio.txt
    if ($LASTEXITCODE -ne 0) { throw "Studio package installation failed" }
    if (-not (Test-Path -LiteralPath "vendor/ffmpeg/ffmpeg.exe")) {
        & (Join-Path $PSScriptRoot "fetch_ffmpeg.ps1")
        if (-not (Test-Path -LiteralPath "vendor/ffmpeg/ffmpeg.exe")) { throw "FFmpeg setup failed" }
    }
    if (-not $SkipOffice -and -not (Test-Path -LiteralPath "vendor/libreoffice/program/soffice.com")) {
        $officeRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot "vendor/libreoffice"))
        & $Python -m office_pack --destination $officeRoot
        if ($LASTEXITCODE -ne 0) { throw "Office engine setup failed" }
    }
    if (-not $SkipModels) {
        & $Python setup_studio_models.py
        if ($LASTEXITCODE -ne 0) { throw "Speech model setup failed" }
    }
    & $Python setup_print.py
    if ($LASTEXITCODE -ne 0) { throw "Print engine setup failed" }
    Write-Host "Studio engines ready. Run: $Python main.py"
} finally {
    Pop-Location
}
