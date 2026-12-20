# Baut release\HandyLinse.zip.  Aufruf: .\build.ps1 [-Python Pfad] [-Work Ordner]
param([string]$Python = "python", [string]$Work = "$PSScriptRoot\build")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
& $Python -m PyInstaller app\main.py --name HandyLinse --windowed --noconfirm `
  --paths app --add-data "$PSScriptRoot\app\phone.html;." `
  --collect-all pyvirtualcam --collect-all av --collect-binaries aiortc `
  --distpath "$Work\dist" --workpath "$Work\work" --specpath $Work
if ($LASTEXITCODE) { throw "PyInstaller fehlgeschlagen" }
Copy-Item README.md "$Work\dist\HandyLinse\ANLEITUNG.txt"
Copy-Item LICENSE "$Work\dist\HandyLinse\LICENSE.txt"
New-Item -ItemType Directory -Force release | Out-Null
Compress-Archive "$Work\dist\HandyLinse" release\HandyLinse.zip -Force
