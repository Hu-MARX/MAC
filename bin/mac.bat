@echo off
rem MAC launcher - start the server if needed, then open the browser.
set MAC_HOME=%~dp0..
netstat -ano | findstr "LISTENING" | findstr ":8420" >nul
if not errorlevel 1 (
    echo MAC is already running.
    start "" http://127.0.0.1:8420/?v=phase3-137bf12
    exit /b 0
)
start "MAC Server" /min cmd /c "cd /d %MAC_HOME% && set PYTHONUTF8=1&& set PYTHONIOENCODING=utf-8&& .venv\Scripts\python.exe -m mac.main"
echo Starting MAC server...
timeout /t 4 >nul
start "" http://127.0.0.1:8420/?v=phase3-137bf12
