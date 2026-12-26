@echo off
rem Called by the .bat files in the parent folder. ASCII only: cmd misparses UTF-8 batch text.
setlocal
cd /d "%~dp0.."
set "PYCMD="
for %%V in (3.12 3.13 3.11 3.14 3.10) do if not defined PYCMD (
  py -%%V -c "import sys" >nul 2>nul && set "PYCMD=py -%%V"
)
if not defined PYCMD (
  python -c "import sys; sys.exit(sys.version_info[:2] < (3, 10))" >nul 2>nul && set "PYCMD=python"
)
if not defined PYCMD (
  type scripts\need_python.txt
  exit /b 1
)
%PYCMD% scripts\install.py %*
exit /b %errorlevel%
