@echo off
rem Start AirBridge on Windows. The first time it also installs what it needs.
setlocal
cd /d "%~dp0.."
set "VENV=desktop\.venv"

if not exist "%VENV%\Scripts\python.exe" (
  set "PYV="
  for %%V in (3.12 3.11 3.13 3.10) do if not defined PYV py -%%V -c "import tkinter" >nul 2>&1 && set "PYV=%%V"
  if not defined PYV (
    echo Serve Python 3.12. Installalo con:
    echo   winget install Python.Python.3.12
    echo poi riapri questo file.
    if not defined CI pause
    exit /b 1
  )
  setlocal enabledelayedexpansion
  py -!PYV! -m venv "%VENV%" || exit /b 1
  endlocal
)

fc /b desktop\requirements.txt "%VENV%\.requirements" >nul 2>&1
if errorlevel 1 (
  echo Installo i componenti...
  "%VENV%\Scripts\python.exe" -m pip install -q -r desktop\requirements.txt || exit /b 1
  copy /y desktop\requirements.txt "%VENV%\.requirements" >nul
)

if "%~1"=="--setup-only" exit /b 0
start "" "%VENV%\Scripts\pythonw.exe" desktop\app.py
