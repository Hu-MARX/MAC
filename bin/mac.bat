@echo off
setlocal
set "MAC_HOME=%~dp0.."
cd /d "%MAC_HOME%"

if /I "%~1"=="update" goto mac_update

set MAC_RUNNING=0
if exist "data\runtime\mac.pid" (
    set /p MAC_PID=<"data\runtime\mac.pid"
    tasklist /FI "PID eq %MAC_PID%" 2>nul | findstr /R /C:" %MAC_PID% " >nul
    if not errorlevel 1 set MAC_RUNNING=1
)
if "%MAC_RUNNING%"=="1" (
    echo MAC is already running.
    start "" http://127.0.0.1:8420/
    exit /b 0
)

if not exist ".venv\Scripts\python.exe" (
    echo MAC is not installed. Run powershell -ExecutionPolicy Bypass -File install.ps1
    exit /b 1
)

start "" /min cmd /c "timeout /t 2 >nul && start http://127.0.0.1:8420/"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo Starting MAC at http://127.0.0.1:8420/ (Ctrl+C stops the server)
".venv\Scripts\python.exe" -m mac.launcher
exit /b %errorlevel%

:mac_update
if not exist ".venv\Scripts\python.exe" (
    echo MAC is not installed. Run powershell -ExecutionPolicy Bypass -File install.ps1
    exit /b 1
)
shift
".venv\Scripts\python.exe" -m mac.cli update %*
exit /b %errorlevel%
