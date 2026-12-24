# Builds the Windows download: dist\Oko-win-<version>.zip (source + start files, no venv or models).
param([string]$Version = "v1.0")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$stage = Join-Path $root "dist\Oko"
$zip = Join-Path $root "dist\Oko-win-$Version.zip"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Force $stage | Out-Null
$items = "agent", "bench", "scripts", "docs", "README.md", "ARCHITECTURE.md", "BENCHMARKS.md",
         "requirements.txt", "setup.ps1", "Start Oko.bat", "Start Oko (safe mode).bat", "LICENSE"
foreach ($i in $items) { if (Test-Path (Join-Path $root $i)) { Copy-Item (Join-Path $root $i) $stage -Recurse } }
Get-ChildItem $stage -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Get-ChildItem (Join-Path $stage "bench") -Directory | Where-Object { $_.Name -in "wavs", "results", "voice_samples" } | Remove-Item -Recurse -Force
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path $stage -DestinationPath $zip
"{0}  {1:N1} MB" -f $zip, ((Get-Item $zip).Length / 1MB)
