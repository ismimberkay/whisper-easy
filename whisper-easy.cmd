@echo off
setlocal
set "ROOT=%~dp0"
set "VENV="

if defined WHISPER_VENV (
    if exist "%WHISPER_VENV%\Scripts\pythonw.exe" set "VENV=%WHISPER_VENV%"
)
if not defined VENV (
    if exist "%ROOT%.venv\Scripts\pythonw.exe" set "VENV=%ROOT%.venv"
)
if not defined VENV (
    if exist "%ROOT%..\whisper-env\Scripts\pythonw.exe" set "VENV=%ROOT%..\whisper-env"
)

if not defined VENV (
    echo Python virtual environment not found.
    echo Run setup.ps1 first: powershell -ExecutionPolicy Bypass -File "%ROOT%setup.ps1"
    pause
    exit /b 1
)

set "PYTHONPATH=%ROOT%"
cd /d "%ROOT%"
start "" "%VENV%\Scripts\pythonw.exe" -m src.gui
exit /b 0
