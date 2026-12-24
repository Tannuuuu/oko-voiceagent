# One-time setup on Windows: venv, dependencies, and the 40 MB offline speech model.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -r requirements.txt
$model = "models\vosk-model-small-en-us-0.15"
if (-not (Test-Path $model)) {
    New-Item -ItemType Directory -Force models | Out-Null
    Invoke-WebRequest https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip -OutFile models\vosk.zip
    Expand-Archive models\vosk.zip -DestinationPath models
    Remove-Item models\vosk.zip
}
Write-Host "Ready. Double-click \"Start Oko.bat\" to run it."
