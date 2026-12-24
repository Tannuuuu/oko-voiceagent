@echo off
rem Double-click to start Oko. First run installs everything (a few minutes).
cd /d "%~dp0"
title Oko

if not exist ".venv\Scripts\python.exe" (
    where python >nul 2>nul || (
        echo Python 3.11 or newer is needed. Get it from https://www.python.org/downloads/
        echo Tick "Add python.exe to PATH" during install, then double-click this file again.
        pause
        exit /b 1
    )
    echo First run: installing Oko. This takes a few minutes...
    powershell -NoProfile -ExecutionPolicy Bypass -File setup.ps1 || (pause & exit /b 1)
)

if "%GEMINI_API_KEY%"=="" (
    for /f "tokens=2,*" %%a in ('reg query HKCU\Environment /v GEMINI_API_KEY 2^>nul ^| find "GEMINI_API_KEY"') do set "GEMINI_API_KEY=%%b"
)
if "%GEMINI_API_KEY%"=="" (
    echo.
    echo Oko needs a free Google Gemini key. Get one at https://aistudio.google.com/apikey
    set /p GEMINI_API_KEY=Paste your key here and press Enter:
)
if "%GEMINI_API_KEY%"=="" (
    echo No key entered. Run this file again when you have one.
    pause
    exit /b 1
)
setx GEMINI_API_KEY "%GEMINI_API_KEY%" >nul

".venv\Scripts\python.exe" -m agent %*
pause
