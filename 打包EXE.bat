@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
call scripts\setup.bat --dev
if errorlevel 1 goto end
.venv\Scripts\python.exe scripts\build_exe.py
:end
set "RC=%errorlevel%"
if not defined ES_NOPAUSE pause
exit /b %RC%
