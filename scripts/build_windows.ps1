param(
  [string]$Python = ".venv\Scripts\python.exe",
  [switch]$WithInstaller
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (!(Test-Path $Python)) {
  throw "Python interpreter not found: $Python"
}

& $Python -m pip install -U pip
& $Python -m pip install -e ".[desktop,packaging,wake,ai,security,browser_automation,automation,ocr]"

if (Test-Path "build") { Remove-Item -Recurse -Force "build" }
if (Test-Path "dist") { Remove-Item -Recurse -Force "dist" }

& $Python -m PyInstaller `
  --noconfirm `
  --clean `
  "packaging\pyinstaller\LisaVoice.windows.spec"

Write-Host "Build complete: dist\LisaVoice.exe"

if ($WithInstaller) {
  if (Get-Command "iscc.exe" -ErrorAction SilentlyContinue) {
    & iscc.exe ".\packaging\windows\LisaVoice.iss"
    Write-Host "Installer complete (Inno Setup)."
  } else {
    Write-Warning "Inno Setup not found. Skip installer."
  }
}
