@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\setup.ps1 with Python 3.11 first. See README.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" "scripts\launch_studio.py"
if errorlevel 1 pause
