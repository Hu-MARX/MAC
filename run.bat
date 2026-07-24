@echo off
cd /d %~dp0

rem If already running, just open the page
netstat -ano | findstr "LISTENING" | findstr ":8420" >nul
if not errorlevel 1 (
    echo MAC is already running, opening browser...
    start "" http://127.0.0.1:8420
    exit /b 0
)

rem Open the browser after a short delay (server needs a few seconds to boot)
start "" /min cmd /c "timeout /t 3 >nul && start http://127.0.0.1:8420"

set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo Starting MAC server on http://127.0.0.1:8420 (close this window to stop)...
".venv\Scripts\python.exe" -m mac.main
