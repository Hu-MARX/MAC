@echo off
cd /d %~dp0

rem The server owns data\runtime\mac.pid; do not infer ownership from Python.
set MAC_RUNNING=0
if exist "data\runtime\mac.pid" (
    set /p MAC_PID=<"data\runtime\mac.pid"
    tasklist /FI "PID eq %MAC_PID%" 2>nul | findstr /R /C:" %MAC_PID% " >nul
    if not errorlevel 1 set MAC_RUNNING=1
)
if "%MAC_RUNNING%"=="1" (
    echo MAC is already running, opening browser...
    start "" http://127.0.0.1:8420
    exit /b 0
)

rem Open the browser after a short delay (server needs a few seconds to boot)
start "" /min cmd /c "timeout /t 3 >nul && start http://127.0.0.1:8420"

set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo Starting MAC server on http://127.0.0.1:8420 (close this window to stop)...
".venv\Scripts\python.exe" -m mac.launcher
