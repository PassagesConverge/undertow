# Builds undertow-audio-helper.exe into resources/, for local dev builds and CI alike.
#
# Requires an MSVC dev environment on PATH (cl.exe/link.exe) -- either run this from a
# "Developer PowerShell for VS" shortcut, or call vcvarsall.bat first. CI sets this up via
# the ilammy/msvc-dev-cmd action (see .github/workflows/build.yml).

$ErrorActionPreference = "Stop"

if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
    throw "cl.exe not found on PATH -- run this from a Developer PowerShell for VS (or after vcvarsall.bat)."
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$outDir = Join-Path $scriptDir "..\..\resources"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$outDir = Resolve-Path $outDir

$source = Join-Path $scriptDir "AudioCaptureHelper.cpp"
$outExe = Join-Path $outDir "undertow-audio-helper.exe"

& cl.exe /nologo /O2 /EHsc /std:c++17 /DUNICODE /D_UNICODE `
    $source `
    /Fe:"$outExe" /Fo:"$outDir\" `
    /link ole32.lib mmdevapi.lib uuid.lib user32.lib

if ($LASTEXITCODE -ne 0) {
    throw "Build failed with exit code $LASTEXITCODE"
}

Remove-Item -ErrorAction SilentlyContinue (Join-Path $outDir "AudioCaptureHelper.obj")

Write-Host "Built $outExe"
