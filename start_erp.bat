@echo off
cd /d "%~dp0"
if exist "ZYERP.exe" (
  start "" "ZYERP.exe"
  exit /b 0
)
set "PYW="
if exist "python\pythonw.exe" set "PYW=python\pythonw.exe"
if not defined PYW if exist ".venv38\Scripts\pythonw.exe" set "PYW=.venv38\Scripts\pythonw.exe"
if not defined PYW (
  echo [ERROR] Python runtime not found.
  echo Please use the portable package or follow README.md to install Python 3.8 first.
  pause
  exit /b 1
)
start "" "%PYW%" "desktop\app.py"
exit /b 0