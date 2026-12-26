@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" goto run
call scripts\setup.bat
if errorlevel 1 (
  pause
  exit /b 1
)
:run
start "" ".venv\Scripts\pythonw.exe" run.py %*
exit /b 0
