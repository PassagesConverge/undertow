# Builds undertow-audio-helper.dll into resources/, for local dev builds and CI alike.
# It's a DLL (not an .exe) because gui_app.py loads it in-process via ctypes rather than
# spawning it as a separate helper process -- see the file header comment in
# AudioCaptureHelper.cpp for the exported function API.
#
# Requires an MSVC dev environment on PATH (cl.exe/link.exe) -- either run this from a
# "Developer PowerShell for VS" shortcut, or call vcvarsall.bat first. CI sets this up via
# Visual Studio's Launch-VsDevShell.ps1 (see .github/workflows/build.yml).

$ErrorActionPreference = "Stop"

if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
    throw "cl.exe not found on PATH -- run this from a Developer PowerShell for VS (or after vcvarsall.bat)."
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$outDir = Join-Path $scriptDir "..\..\resources"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$outDir = Resolve-Path $outDir

$source = Join-Path $scriptDir "AudioCaptureHelper.cpp"
$outDll = Join-Path $outDir "undertow-audio-helper.dll"

& cl.exe /nologo /O2 /EHsc /std:c++17 /DUNICODE /D_UNICODE /LD `
    $source `
    /Fe:"$outDll" /Fo:"$outDir\" `
    /link ole32.lib mmdevapi.lib uuid.lib user32.lib version.lib

if ($LASTEXITCODE -ne 0) {
    throw "Build failed with exit code $LASTEXITCODE"
}

Remove-Item -ErrorAction SilentlyContinue (Join-Path $outDir "AudioCaptureHelper.obj")
Remove-Item -ErrorAction SilentlyContinue (Join-Path $outDir "undertow-audio-helper.lib")
Remove-Item -ErrorAction SilentlyContinue (Join-Path $outDir "undertow-audio-helper.exp")

Write-Host "Built $outDll"
