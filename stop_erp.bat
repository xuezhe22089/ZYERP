@echo off
cd /d "%~dp0"
if not exist "data\server.pid" (
  echo ERP server is not running.
  pause
  exit /b 0
)
set /p PID=<"data\server.pid"
echo Stopping ERP server PID %PID% ...
taskkill /PID %PID% /F >nul 2>nul
if exist "data\server.pid" del /q "data\server.pid"
if exist "data\server.port" del /q "data\server.port"
echo Done.
pause